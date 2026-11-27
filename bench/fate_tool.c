// SPDX-License-Identifier: GPL-2.0
/*
 * fate_tool - verification and overhead tool for the FATE kernel module.
 *
 *   fate_tool server <port> [cc]      (cc is set on the listener; accepted sockets inherit it)
 *   fate_tool classtest <ip> <port> [expect_default_short]
 *   fate_tool demotest <ip> <port> <mbytes>
 *   fate_tool connbench <ip> <port> <n> <none|mark|predict> <cc> [rows.f32]
 *   fate_tool bulk <ip> <port> <seconds> <cc> <class 0|1|2>
 *
 * classtest/demotest read the per-flow state through TCP_CC_INFO; tcp_fate.c
 * reports it in the (otherwise unused) dctcp_ab_ecn / dctcp_ab_tot fields:
 *   ab_ecn = current class (1 = short), ab_tot bit0 = class came from SO_MARK,
 *   ab_tot bit1 = flow was demoted.
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <linux/inet_diag.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/epoll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include "libfate.h"

#ifndef TCP_CC_INFO
#define TCP_CC_INFO 26
#endif

static uint64_t now_ns(void)
{
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (uint64_t)ts.tv_sec * 1000000000ull + ts.tv_nsec;
}

static int cmp_u64(const void *a, const void *b)
{
	uint64_t x = *(const uint64_t *)a, y = *(const uint64_t *)b;

	return (x > y) - (x < y);
}

static void summarize(const char *name, uint64_t *v, size_t n)
{
	double sum = 0;
	size_t i;

	if (!n)
		return;
	qsort(v, n, sizeof(*v), cmp_u64);
	for (i = 0; i < n; i++)
		sum += v[i];
	printf("%s n=%zu mean_ns=%.0f p50_ns=%lu p90_ns=%lu p99_ns=%lu max_ns=%lu\n",
	       name, n, sum / n, v[n / 2], v[n * 9 / 10], v[n * 99 / 100], v[n - 1]);
}

static int set_cc(int fd, const char *cc)
{
	if (!cc || !*cc || !strcmp(cc, "-"))
		return 0;
	if (setsockopt(fd, IPPROTO_TCP, TCP_CONGESTION, cc, strlen(cc)) < 0) {
		fprintf(stderr, "TCP_CONGESTION %s: %s\n", cc, strerror(errno));
		return -1;
	}
	return 0;
}

static int dial_prepare(const char *ip, int port, struct sockaddr_in *sa)
{
	memset(sa, 0, sizeof(*sa));
	sa->sin_family = AF_INET;
	sa->sin_port = htons(port);
	return inet_pton(AF_INET, ip, &sa->sin_addr) == 1 ? 0 : -1;
}

/* ---------------------------------------------------------------- server */
/*
 * Single-threaded epoll drain server: accepts every connection, discards what
 * it reads and closes on EOF/error. No per-connection threads, so tens of
 * thousands of short connections cannot exhaust thread/memory limits.
 */
static int cmd_server(int port, const char *cc)
{
	int s = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK, 0), one = 1;
	struct sockaddr_in sa = { .sin_family = AF_INET, .sin_port = htons(port) };
	int ep = epoll_create1(0);
	struct epoll_event ev = { .events = EPOLLIN, .data.fd = s }, evs[256];
	static char buf[1 << 16];

	setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
	if (bind(s, (void *)&sa, sizeof(sa)) < 0 || listen(s, 4096) < 0) {
		perror("bind/listen");
		return 1;
	}
	if (cc && set_cc(s, cc) < 0)
		return 1;
	epoll_ctl(ep, EPOLL_CTL_ADD, s, &ev);
	for (;;) {
		int n = epoll_wait(ep, evs, 256, -1), i;

		for (i = 0; i < n; i++) {
			int fd = evs[i].data.fd;

			if (fd == s) {
				int c;

				while ((c = accept4(s, NULL, NULL, SOCK_NONBLOCK)) >= 0) {
					struct epoll_event ce = { .events = EPOLLIN, .data.fd = c };

					if (epoll_ctl(ep, EPOLL_CTL_ADD, c, &ce) < 0)
						close(c);
				}
				continue;
			}
			for (;;) {
				ssize_t r = read(fd, buf, sizeof(buf));

				if (r > 0)
					continue;
				if (r < 0 && (errno == EAGAIN || errno == EWOULDBLOCK))
					break;
				close(fd);	/* EOF or error; close removes it from epoll */
				break;
			}
		}
	}
}

/* ----------------------------------------------------------- state probe */
struct flow_state { int ok; unsigned is_short, from_mark, demoted, alpha; char cc[16]; };

static struct flow_state read_state(int fd)
{
	struct flow_state st = { 0 };
	union { struct tcp_dctcp_info d; char raw[64]; } info;
	socklen_t len = sizeof(info);
	socklen_t cl = sizeof(st.cc);

	memset(&info, 0, sizeof(info));
	getsockopt(fd, IPPROTO_TCP, TCP_CONGESTION, st.cc, &cl);
	if (getsockopt(fd, IPPROTO_TCP, TCP_CC_INFO, &info, &len) == 0 && len >= sizeof(info.d)) {
		st.ok = 1;
		st.alpha = info.d.dctcp_alpha;
		st.is_short = info.d.dctcp_ab_ecn;
		st.from_mark = info.d.dctcp_ab_tot & 1;
		st.demoted = (info.d.dctcp_ab_tot >> 1) & 1;
	}
	return st;
}

static long read_counter(const char *name)
{
	char path[128], buf[32] = "";
	FILE *f;

	snprintf(path, sizeof(path), "/sys/module/tcp_fate/parameters/%s", name);
	f = fopen(path, "r");
	if (!f)
		return -1;
	if (!fgets(buf, sizeof(buf), f))
		buf[0] = 0;
	fclose(f);
	return atol(buf);
}

static int connect_marked(const char *ip, int port, const char *cc, int use_mark, unsigned int mark)
{
	struct sockaddr_in sa;
	int fd = socket(AF_INET, SOCK_STREAM, 0);

	if (fd < 0 || dial_prepare(ip, port, &sa) < 0 || set_cc(fd, cc) < 0)
		return -1;
	if (use_mark && setsockopt(fd, SOL_SOCKET, SO_MARK, &mark, sizeof(mark)) < 0) {
		perror("SO_MARK");
		return -1;
	}
	if (connect(fd, (void *)&sa, sizeof(sa)) < 0) {
		perror("connect");
		return -1;
	}
	return fd;
}

/* -------------------------------------------------------------- classtest */
static int cmd_classtest(const char *ip, int port, int default_short)
{
	static const struct { const char *name; int use; unsigned mark; int exp_short, exp_mark; } cases[] = {
		{ "no mark",                 0, 0,     -1, 0 },
		{ "mark LONG (1)",           1, 1,      0, 1 },
		{ "mark SHORT (2)",          1, 2,      1, 1 },
		{ "mark invalid class (3)",  1, 3,     -1, 0 },
		{ "foreign mark bits only",  1, 0x100, -1, 0 },
		{ "SHORT + foreign bits",    1, 0x102,  1, 1 },
		{ "LONG + foreign bits",     1, 0xff01, 0, 1 },
	};
	int i, fails = 0;

	for (i = 0; i < (int)(sizeof(cases) / sizeof(cases[0])); i++) {
		int fd = connect_marked(ip, port, "fate", cases[i].use, cases[i].mark);
		struct flow_state st;
		int exp_short = cases[i].exp_short < 0 ? default_short : cases[i].exp_short;
		int pass;

		if (fd < 0) { printf("FAIL %-26s connect error\n", cases[i].name); fails++; continue; }
		st = read_state(fd);
		pass = st.ok && !strcmp(st.cc, "fate") && st.is_short == (unsigned)exp_short &&
		       st.from_mark == (unsigned)cases[i].exp_mark && !st.demoted;
		printf("%s %-26s cc=%s is_short=%u from_mark=%u (expected %d/%d)\n",
		       pass ? "PASS" : "FAIL", cases[i].name, st.cc, st.is_short,
		       st.from_mark, exp_short, cases[i].exp_mark);
		fails += !pass;
		close(fd);
	}
	printf("counters: pred_short=%ld pred_long=%ld unknown=%ld demoted=%ld\n",
	       read_counter("stat_pred_short"), read_counter("stat_pred_long"),
	       read_counter("stat_unknown"), read_counter("stat_demoted"));
	return fails ? 1 : 0;
}

/* --------------------------------------------------------------- demotest */
static int cmd_demotest(const char *ip, int port, long mbytes)
{
	long d0 = read_counter("stat_demoted");
	int fd_s = connect_marked(ip, port, "fate", 1, FATE_CLASS_SHORT);
	int fd_l = connect_marked(ip, port, "fate", 1, FATE_CLASS_LONG);
	static char buf[1 << 16];
	long sent = 0;
	struct flow_state a0, a1, b1;
	int pass;

	if (fd_s < 0 || fd_l < 0)
		return 1;
	a0 = read_state(fd_s);
	while (sent < mbytes * 1000000L) {
		ssize_t n = write(fd_s, buf, sizeof(buf));
		ssize_t m = write(fd_l, buf, sizeof(buf));

		if (n < 0 || m < 0) { perror("write"); return 1; }
		sent += n;
	}
	a1 = read_state(fd_s);
	b1 = read_state(fd_l);
	pass = a0.is_short == 1 && a1.demoted == 1 && a1.is_short == 0 && b1.is_short == 0 && !b1.demoted;
	printf("%s demotion: predicted-short before=%u after=%u demoted=%u | predicted-long after=%u demoted=%u | demoted counter +%ld\n",
	       pass ? "PASS" : "FAIL", a0.is_short, a1.is_short, a1.demoted, b1.is_short, b1.demoted,
	       read_counter("stat_demoted") - d0);
	close(fd_s);
	close(fd_l);
	return pass ? 0 : 1;
}

/* -------------------------------------------------------------- connbench */
static int cmd_connbench(const char *ip, int port, int n, const char *mode, const char *cc, const char *rows_path)
{
	struct sockaddr_in sa;
	uint64_t *t_conn = malloc(n * sizeof(uint64_t)), *t_pred = malloc(n * sizeof(uint64_t));
	uint64_t *t_mark = malloc(n * sizeof(uint64_t)), *t_all = malloc(n * sizeof(uint64_t));
	float *rows = NULL;
	size_t nrows = 0;
	int i, do_mark = strcmp(mode, "none"), do_pred = !strcmp(mode, "predict");
	struct linger lg = { 1, 0 };	/* abortive close: avoid TIME_WAIT exhaustion */

	if (dial_prepare(ip, port, &sa) < 0)
		return 1;
	if (do_pred) {
		FILE *f = fopen(rows_path, "rb");
		long sz;

		if (!f) { perror(rows_path); return 1; }
		fseek(f, 0, SEEK_END); sz = ftell(f); rewind(f);
		nrows = sz / (FATE_NUM_FEATURES * sizeof(float));
		rows = malloc(sz);
		if (fread(rows, 1, sz, f) != (size_t)sz) return 1;
		fclose(f);
	}
	srand(7);
	for (i = -200; i < n; i++) {		/* first 200 are warm-up */
		int fd = socket(AF_INET, SOCK_STREAM, 0);
		uint64_t a, b, c, d;
		unsigned int cls = FATE_CLASS_SHORT;

		if (fd < 0 || set_cc(fd, cc) < 0)
			return 1;
		setsockopt(fd, SOL_SOCKET, SO_LINGER, &lg, sizeof(lg));
		a = now_ns();
		if (do_pred)
			cls = fate_predict_class(rows + (size_t)(rand() % nrows) * FATE_NUM_FEATURES, 0.5f);
		b = now_ns();
		if (do_mark && fate_set_socket_class(fd, cls) < 0) {
			perror("SO_MARK");
			return 1;
		}
		c = now_ns();
		if (connect(fd, (void *)&sa, sizeof(sa)) < 0) {
			perror("connect");
			return 1;
		}
		d = now_ns();
		close(fd);
		if (i >= 0) {
			t_pred[i] = b - a; t_mark[i] = c - b; t_conn[i] = d - c; t_all[i] = d - a;
		}
	}
	printf("mode=%s cc=%s\n", mode, cc);
	if (do_pred)
		summarize("predict ", t_pred, n);
	if (do_mark)
		summarize("setsockopt(SO_MARK)", t_mark, n);
	summarize("connect()", t_conn, n);
	summarize("predict+mark+connect()", t_all, n);
	return 0;
}

/* ------------------------------------------------------------------- bulk */
static int cmd_bulk(const char *ip, int port, int secs, const char *cc, int cls)
{
	int fd = connect_marked(ip, port, cc, cls != 0, cls);
	static char buf[1 << 16];
	uint64_t t0 = now_ns(), end = t0 + (uint64_t)secs * 1000000000ull, bytes = 0;
	uint64_t next_sample = t0 + 50000000ull;	/* sample alpha every 50 ms */
	uint64_t *alpha = malloc(((size_t)secs * 20 + 64) * sizeof(uint64_t));
	size_t na = 0, ncwnd = 0;
	uint64_t cwnd_sum = 0;
	struct tcp_info ti;
	socklen_t len = sizeof(ti);
	struct flow_state st;
	uint64_t a_mean = 0, a_p50 = 0, a_p90 = 0;

	if (fd < 0)
		return 1;
	while (now_ns() < end) {
		ssize_t n = write(fd, buf, sizeof(buf));
		uint64_t t = now_ns();

		if (n < 0) { perror("write"); return 1; }
		bytes += n;
		if (t >= next_sample && na < (size_t)secs * 20 + 32) {
			struct flow_state s2 = read_state(fd);
			struct tcp_info t2;
			socklen_t l2 = sizeof(t2);

			if (s2.ok)
				alpha[na++] = s2.alpha;
			if (getsockopt(fd, IPPROTO_TCP, TCP_INFO, &t2, &l2) == 0) {
				cwnd_sum += t2.tcpi_snd_cwnd;
				ncwnd++;
			}
			next_sample += 50000000ull;
		}
	}
	st = read_state(fd);
	getsockopt(fd, IPPROTO_TCP, TCP_INFO, &ti, &len);
	if (na > 8) {
		/* second half only: skip the slow-start / alpha_on_init transient */
		size_t h = na / 2, i, m = na - h;
		uint64_t sum = 0;

		qsort(alpha + h, m, sizeof(*alpha), cmp_u64);
		for (i = h; i < na; i++)
			sum += alpha[i];
		a_mean = sum / m; a_p50 = alpha[h + m / 2]; a_p90 = alpha[h + m * 9 / 10];
	}
	printf("cc=%s class=%d bytes=%lu secs=%.3f mbps=%.1f retrans=%u cwnd=%u is_short=%u demoted=%u "
	       "alpha_mean_q10=%lu alpha_p50_q10=%lu alpha_p90_q10=%lu alpha_last_q10=%u cc_end=%s ecn=%d ecn_seen=%d ssthresh=%u cwnd_mean=%.1f\n",
	       cc, cls, bytes, (now_ns() - t0) / 1e9, bytes * 8.0 / ((now_ns() - t0) / 1e9) / 1e6,
	       ti.tcpi_total_retrans, ti.tcpi_snd_cwnd, st.is_short, st.demoted,
	       (unsigned long)a_mean, (unsigned long)a_p50, (unsigned long)a_p90, st.alpha,
	       st.cc, !!(ti.tcpi_options & TCPI_OPT_ECN), !!(ti.tcpi_options & TCPI_OPT_ECN_SEEN), ti.tcpi_snd_ssthresh,
	       ncwnd ? (double)cwnd_sum / ncwnd : 0.0);
	{
		struct linger lg = { 1, 0 };	/* abort: no lingering sockets (benchmark hygiene) */

		setsockopt(fd, SOL_SOCKET, SO_LINGER, &lg, sizeof(lg));
	}
	close(fd);
	return 0;
}

int main(int argc, char **argv)
{
	if (argc >= 3 && !strcmp(argv[1], "server"))
		return cmd_server(atoi(argv[2]), argc > 3 ? argv[3] : NULL);
	if (argc >= 4 && !strcmp(argv[1], "classtest"))
		return cmd_classtest(argv[2], atoi(argv[3]), argc > 4 ? atoi(argv[4]) : 0);
	if (argc >= 5 && !strcmp(argv[1], "demotest"))
		return cmd_demotest(argv[2], atoi(argv[3]), atol(argv[4]));
	if (argc >= 7 && !strcmp(argv[1], "connbench"))
		return cmd_connbench(argv[2], atoi(argv[3]), atoi(argv[4]), argv[5], argv[6],
				     argc > 7 ? argv[7] : NULL);
	if (argc >= 7 && !strcmp(argv[1], "bulk"))
		return cmd_bulk(argv[2], atoi(argv[3]), atoi(argv[4]), argv[5], atoi(argv[6]));
	fprintf(stderr, "see header of bench/fate_tool.c for usage\n");
	return 2;
}
