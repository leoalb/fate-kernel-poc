// SPDX-License-Identifier: GPL-2.0
/*
 * TCP FA-DCTCP - Flow-Aware Data Center TCP
 *
 * Built on Linux DCTCP (RFC 8257) with a flow-aware cwnd reduction rule:
 *
 *   cwnd = cwnd * (1 - alpha^beta / 2)
 *
 * where alpha is the EWMA of CE marks in the previous window, and beta is:
 *   - 1 for long flows (DCTCP-compatible behavior)
 *   - 2 for short flows when alpha > 0.6
 *   - 3 for short flows otherwise
 *
 * This file is designed for Linux 5.15+ kernels and intentionally reuses
 * DCTCP's accounting/state machine, only changing the multiplicative
 * decrease factor used during congestion response.
 */

#include <linux/inet_diag.h>
#include <linux/math64.h>
#include <linux/module.h>
#include "fate_compat.h"

#define FADCTCP_MAX_ALPHA 1024U
#define FADCTCP_SHIFT_G 4

/* 0.6 in Q10 (1024 scaling) */
#define FADCTCP_ALPHA_06 ((6 * FADCTCP_MAX_ALPHA) / 10)

/*
 * A practical short-flow discriminator.
 *
 * tp->data_segs_out is cumulative across the connection lifetime and is
 * available in 5.15 kernels. Flows with fewer than this many data segments
 * are treated as short.
 */
static unsigned int short_flow_thresh = 1000;
module_param(short_flow_thresh, uint, 0644);
MODULE_PARM_DESC(short_flow_thresh,
	"data segments threshold to classify short flows");

struct fadctcp {
	u32 old_delivered;
	u32 old_delivered_ce;
	u32 prior_rcv_nxt;
	u32 dctcp_alpha;
	u32 next_seq;
	u32 ce_state;
	u32 loss_cwnd;
};

/* Reno fallback used when ECN was not negotiated (defined at the end). */
static struct tcp_congestion_ops fadctcp_reno;

static inline bool fadctcp_is_short_flow(const struct tcp_sock *tp)
{
	return tp->data_segs_out < short_flow_thresh;
}

static inline u32 fadctcp_select_beta(const struct tcp_sock *tp, u32 alpha_q10)
{
	if (!fadctcp_is_short_flow(tp))
		return 1;

	if (alpha_q10 > FADCTCP_ALPHA_06)
		return 2;

	return 3;
}

/*
 * Response to packet loss (fast recovery and RTO), selectable at load time and at runtime:
 *
 *   loss_response=0  (default)  alpha-based, cwnd * (1 - alpha^beta / 2), the same function
 *                               as for ECN. This mirrors the ns-3 model, whose
 *                               TcpDctcp::GetSsThresh() serves ECN, recovery and RTO.
 *   loss_response=1             halve, like Linux DCTCP (RFC 8257 s.3.5): the alpha-based
 *                               ssthresh() is kept for ECN only and is overridden on loss from
 *                               set_state(Recovery) / CA_EVENT_LOSS with max(cwnd / 2, 2);
 *                               undo then uses loss_cwnd as DCTCP does.
 *
 * The value is read at each loss event, so it can be changed on the fly:
 *   echo 1 > /sys/module/tcp_fadctcp/parameters/loss_response
 */
#define FADCTCP_LOSS_ALPHA	0U
#define FADCTCP_LOSS_HALVE	1U

static unsigned int loss_response = FADCTCP_LOSS_ALPHA;

static int fadctcp_loss_response_set(const char *val, const struct kernel_param *kp)
{
	unsigned int v;
	int ret = kstrtouint(val, 0, &v);

	if (ret)
		return ret;
	if (v > FADCTCP_LOSS_HALVE)
		return -EINVAL;
	return param_set_uint(val, kp);
}

static const struct kernel_param_ops fadctcp_loss_response_ops = {
	.set = fadctcp_loss_response_set,
	.get = param_get_uint,
};

module_param_cb(loss_response, &fadctcp_loss_response_ops, &loss_response, 0644);
MODULE_PARM_DESC(loss_response,
	"window reduction on packet loss: 0 = alpha-based (default, as ns-3), 1 = halve (as Linux DCTCP)");

/*
 * Fraction of the window to give up, in Q20:  alpha^beta / 2,  alpha in [0,1].
 *
 * The cut is rounded down, cwnd - floor(cwnd * alpha^beta / 2), exactly like
 * Linux DCTCP's  cwnd - ((cwnd * alpha) >> 11)  for beta = 1. Rounding the
 * *result* down instead cuts at least one extra segment per reduction at small
 * windows and small alpha, which biases the flow below DCTCP's operating point.
 */
static u32 fadctcp_reduction_q20(u32 alpha_q10, u32 beta)
{
	u64 num = alpha_q10;
	u64 alpha_pow_q10 = FADCTCP_MAX_ALPHA;

	while (beta--)
		alpha_pow_q10 = div_u64(alpha_pow_q10 * num, FADCTCP_MAX_ALPHA);

	/* alpha^beta / 2 in Q20 */
	return min_t(u64, (alpha_pow_q10 << 10) >> 1, 1U << 20);
}

static void fadctcp_reset(const struct tcp_sock *tp,
			  struct fadctcp *ca)
{
	ca->next_seq = tp->snd_nxt;
	ca->old_delivered = tp->delivered;
	ca->old_delivered_ce = tp->delivered_ce;
}

/*
 * Same accounting as Linux DCTCP: alpha is updated once per window of data
 * (when snd_una passes the sequence recorded at the previous update), on every
 * ACK, not only on ACKs carrying ECE or a window update.
 *   alpha = (1 - g) * alpha + g * F
 */
static void fadctcp_update_alpha(struct sock *sk, u32 flags)
{
	const struct tcp_sock *tp = tcp_sk(sk);
	struct fadctcp *ca = inet_csk_ca(sk);

	/* Expired RTT */
	if (!before(tp->snd_una, ca->next_seq)) {
		u32 delivered = tp->delivered - ca->old_delivered;
		u32 delivered_ce = tp->delivered_ce - ca->old_delivered_ce;
		u32 alpha = ca->dctcp_alpha;

		alpha -= min_not_zero(alpha, alpha >> FADCTCP_SHIFT_G);
		if (delivered_ce) {
			delivered_ce <<= (10 - FADCTCP_SHIFT_G);
			delivered_ce /= max(1U, delivered);
			alpha = min(alpha + delivered_ce, FADCTCP_MAX_ALPHA);
		}
		WRITE_ONCE(ca->dctcp_alpha, alpha);
		fadctcp_reset(tp, ca);
	}
}

static void fadctcp_react_to_congestion(struct sock *sk)
{
	struct tcp_sock *tp = tcp_sk(sk);
	struct fadctcp *ca = inet_csk_ca(sk);
	u32 alpha_q10 = READ_ONCE(ca->dctcp_alpha);
	u32 beta = fadctcp_select_beta(tp, alpha_q10);
	u32 cwnd = tcp_snd_cwnd(tp);
	u32 cut = (u32)(((u64)cwnd * fadctcp_reduction_q20(alpha_q10, beta)) >> 20);

	tp->snd_ssthresh = max_t(u32, cwnd - cut, 2U);
}

/* Same as Linux DCTCP's dctcp_react_to_loss(). */
static void fadctcp_react_to_loss(struct sock *sk)
{
	struct tcp_sock *tp = tcp_sk(sk);
	struct fadctcp *ca = inet_csk_ca(sk);

	ca->loss_cwnd = tcp_snd_cwnd(tp);
	tp->snd_ssthresh = max(tcp_snd_cwnd(tp) >> 1U, 2U);
}

static void fadctcp_state(struct sock *sk, u8 new_state)
{
	if (new_state != TCP_CA_Recovery)
		return;

	if (READ_ONCE(loss_response) == FADCTCP_LOSS_HALVE) {
		/* The core has already called ssthresh() (alpha-based); override it. */
		if (new_state != inet_csk(sk)->icsk_ca_state)
			fadctcp_react_to_loss(sk);
		return;
	}

	fadctcp_react_to_congestion(sk);
}

static void fadctcp_cwnd_event(struct sock *sk, enum tcp_ca_event ev)
{
	struct tcp_sock *tp = tcp_sk(sk);
	struct fadctcp *ca = inet_csk_ca(sk);

	switch (ev) {
	case CA_EVENT_ECN_IS_CE:
	case CA_EVENT_ECN_NO_CE:
		fate_ece_ack_update(sk, ev, &ca->prior_rcv_nxt, &ca->ce_state);
		break;
	case CA_EVENT_LOSS:
		if (READ_ONCE(loss_response) == FADCTCP_LOSS_HALVE)
			fadctcp_react_to_loss(sk);
		else
			ca->loss_cwnd = tcp_snd_cwnd(tp);
		break;
	default:
		break;
	}
}

static u32 fadctcp_ssthresh(struct sock *sk)
{
	struct fadctcp *ca = inet_csk_ca(sk);

	ca->loss_cwnd = tcp_snd_cwnd(tcp_sk(sk));
	fadctcp_react_to_congestion(sk);
	return tcp_sk(sk)->snd_ssthresh;
}

static u32 fadctcp_undo_cwnd(struct sock *sk)
{
	const struct fadctcp *ca = inet_csk_ca(sk);

	if (READ_ONCE(loss_response) == FADCTCP_LOSS_HALVE)
		return max(tcp_snd_cwnd(tcp_sk(sk)), ca->loss_cwnd);	/* dctcp_cwnd_undo() */
	return tcp_reno_undo_cwnd(sk);
}

static void fadctcp_init(struct sock *sk)
{
	struct fadctcp *ca = inet_csk_ca(sk);
	struct tcp_sock *tp = tcp_sk(sk);

	/* No ECN negotiated: behave as Reno. The core sets ECT for NEEDS_ECN
	 * algorithms during the handshake, so clear it again (as dctcp_init does).
	 */
	if (!FATE_ECN_NEGOTIATED(tp) && sk->sk_state != TCP_LISTEN &&
	    sk->sk_state != TCP_CLOSE) {
		inet_csk(sk)->icsk_ca_ops = &fadctcp_reno;
		INET_ECN_dontxmit(sk);
		return;
	}

	ca->prior_rcv_nxt = tp->rcv_nxt;
	ca->dctcp_alpha = FADCTCP_MAX_ALPHA;
	ca->loss_cwnd = 0;
	ca->ce_state = 0;
	fadctcp_reset(tp, ca);
}

static size_t fadctcp_get_info(struct sock *sk, u32 ext, int *attr,
			       union tcp_cc_info *info)
{
	const struct fadctcp *ca = inet_csk_ca(sk);

	if (ext & (1 << (INET_DIAG_DCTCPINFO - 1))) {
		*attr = INET_DIAG_DCTCPINFO;
		info->dctcp.dctcp_enabled = 1;
		info->dctcp.dctcp_ce_state = ca->ce_state;
		info->dctcp.dctcp_alpha = ca->dctcp_alpha;
		info->dctcp.dctcp_ab_ecn = 0;
		info->dctcp.dctcp_ab_tot = 0;
		return sizeof(info->dctcp);
	}

	return 0;
}

static struct tcp_congestion_ops fadctcp __read_mostly = {
	.init		= fadctcp_init,
	.in_ack_event	= fadctcp_update_alpha,
	.cwnd_event	= fadctcp_cwnd_event,
	.ssthresh	= fadctcp_ssthresh,
	.cong_avoid	= tcp_reno_cong_avoid,
	.undo_cwnd	= fadctcp_undo_cwnd,
	.set_state	= fadctcp_state,
	.get_info	= fadctcp_get_info,
	.name		= "fadctcp",
	.owner		= THIS_MODULE,
	.flags		= TCP_CONG_NEEDS_ECN,
};

/* Fallback when ECN was not negotiated for the connection: plain Reno. */
static struct tcp_congestion_ops fadctcp_reno __read_mostly = {
	.ssthresh	= tcp_reno_ssthresh,
	.cong_avoid	= tcp_reno_cong_avoid,
	.undo_cwnd	= tcp_reno_undo_cwnd,
	.get_info	= fadctcp_get_info,
	.name		= "fadctcp-reno",
	.owner		= THIS_MODULE,
};

static int __init fadctcp_register(void)
{
	BUILD_BUG_ON(sizeof(struct fadctcp) > ICSK_CA_PRIV_SIZE);
	return tcp_register_congestion_control(&fadctcp);
}

static void __exit fadctcp_unregister(void)
{
	tcp_unregister_congestion_control(&fadctcp);
}

module_init(fadctcp_register);
module_exit(fadctcp_unregister);

MODULE_AUTHOR("fadctcp-kernel contributors");
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("FA-DCTCP TCP congestion control for Linux 5.15+");
MODULE_VERSION("1.0");
