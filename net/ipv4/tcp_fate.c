// SPDX-License-Identifier: GPL-2.0
/*
 * TCP FATE - Flow-size-Aware TransporT with machine-learning Estimates
 *
 * Built on FA-DCTCP / Linux DCTCP (RFC 8257) with the flow-aware cwnd
 * reduction rule:
 *
 *   cwnd = cwnd * (1 - alpha^beta / 2)
 *
 * where alpha is the EWMA of CE marks in the previous window, and beta is:
 *   - 1 for long flows (DCTCP-compatible behavior)
 *   - 2 for short flows when alpha > 0.6
 *   - 3 for short flows otherwise
 *
 * The short/long class is NOT computed in the kernel. A userspace predictor
 * (compiled XGBoost forest, see predictor/) classifies the flow before
 * connect() and hands the result over through the low bits of SO_MARK. FATE
 * reads sk->sk_mark exactly once, in the congestion-control init hook, and
 * caches the class in the per-socket private state. The ACK and congestion
 * fast paths only look at that cached boolean.
 *
 * Misprediction safety net (inherited from FA-DCTCP): a flow predicted short
 * is demoted to long, permanently, once it has sent short_flow_thresh data
 * segments. Flows predicted long are never promoted.
 *
 * Designed for Linux 5.15+ kernels (tested on 7.0).
 */

#include <linux/inet_diag.h>
#include <linux/math64.h>
#include <linux/module.h>
#include "fate_compat.h"

#define FATE_MAX_ALPHA 1024U
#define FATE_SHIFT_G 4

/* 0.6 in Q10 (1024 scaling) */
#define FATE_ALPHA_06 ((6 * FATE_MAX_ALPHA) / 10)

/*
 * Class hand-off from userspace through SO_MARK.
 *
 * Only the bits in mark_mask are interpreted, so other users of SO_MARK
 * (policy routing, netfilter) can coexist on the remaining bits. The masked
 * value, shifted down to bit 0, means:
 *   0 = no classification (unknown)
 *   1 = FATE_CLASS_LONG
 *   2 = FATE_CLASS_SHORT
 * Anything else is also treated as unknown.
 */
#define FATE_CLASS_UNKNOWN	0x0U
#define FATE_CLASS_LONG		0x1U
#define FATE_CLASS_SHORT	0x2U

static unsigned int mark_mask = 0x3;
module_param(mark_mask, uint, 0644);
MODULE_PARM_DESC(mark_mask, "bits of sk_mark that carry the FATE class");

/* Class assumed when the socket carries no valid FATE mark: 0 = long, 1 = short. */
static unsigned int default_class;
module_param(default_class, uint, 0644);
MODULE_PARM_DESC(default_class,
	"class used when no valid FATE mark is present (0 = long, 1 = short)");

/*
 * Reactive demotion (FA-DCTCP rule): a flow predicted short that has already
 * sent this many data segments is treated as long from then on.
 */
static unsigned int short_flow_thresh = 1000;
module_param(short_flow_thresh, uint, 0644);
MODULE_PARM_DESC(short_flow_thresh,
	"data segments after which a predicted-short flow is demoted to long");

/*
 * Diagnostic counters, updated once per flow (init) or once per demotion,
 * never per ACK. Exposed read-only in /sys/module/tcp_fate/parameters/.
 */
static atomic64_t stat_pred_short = ATOMIC64_INIT(0);
static atomic64_t stat_pred_long = ATOMIC64_INIT(0);
static atomic64_t stat_unknown = ATOMIC64_INIT(0);
static atomic64_t stat_demoted = ATOMIC64_INIT(0);

static int fate_stat_get(char *buf, const struct kernel_param *kp)
{
	return sysfs_emit(buf, "%lld\n", (long long)atomic64_read(kp->arg));
}

static const struct kernel_param_ops fate_stat_ops = {
	.get = fate_stat_get,
};

module_param_cb(stat_pred_short, &fate_stat_ops, &stat_pred_short, 0444);
module_param_cb(stat_pred_long, &fate_stat_ops, &stat_pred_long, 0444);
module_param_cb(stat_unknown, &fate_stat_ops, &stat_unknown, 0444);
module_param_cb(stat_demoted, &fate_stat_ops, &stat_demoted, 0444);

struct fate {
	u32 old_delivered;
	u32 old_delivered_ce;
	u32 prior_rcv_nxt;
	u32 dctcp_alpha;
	u32 next_seq;
	u32 ce_state;
	u32 loss_cwnd;
	bool is_short;		/* cached class, cleared on demotion */
	bool class_from_mark;	/* false = default_class was used */
	bool demoted;
};

/* Reno fallback used when ECN was not negotiated (defined at the end). */
static struct tcp_congestion_ops fate_reno;

/* Read the userspace-provided class once; runs only from fate_init(). */
static void fate_classify(const struct sock *sk, struct fate *ca)
{
	u32 cls = READ_ONCE(sk->sk_mark) & mark_mask;

	if (mark_mask)
		cls >>= __ffs(mark_mask);

	switch (cls) {
	case FATE_CLASS_SHORT:
		ca->is_short = true;
		ca->class_from_mark = true;
		atomic64_inc(&stat_pred_short);
		break;
	case FATE_CLASS_LONG:
		ca->is_short = false;
		ca->class_from_mark = true;
		atomic64_inc(&stat_pred_long);
		break;
	default:
		ca->is_short = !!default_class;
		ca->class_from_mark = false;
		atomic64_inc(&stat_unknown);
		break;
	}
}

static inline u32 fate_select_beta(struct fate *ca, const struct tcp_sock *tp,
				   u32 alpha_q10)
{
	if (ca->is_short && tp->data_segs_out >= short_flow_thresh) {
		ca->is_short = false;
		ca->demoted = true;
		atomic64_inc(&stat_demoted);
	}

	if (!ca->is_short)
		return 1;

	if (alpha_q10 > FATE_ALPHA_06)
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
 *   echo 1 > /sys/module/tcp_fate/parameters/loss_response
 */
#define FATE_LOSS_ALPHA	0U
#define FATE_LOSS_HALVE	1U

static unsigned int loss_response = FATE_LOSS_ALPHA;

static int fate_loss_response_set(const char *val, const struct kernel_param *kp)
{
	unsigned int v;
	int ret = kstrtouint(val, 0, &v);

	if (ret)
		return ret;
	if (v > FATE_LOSS_HALVE)
		return -EINVAL;
	return param_set_uint(val, kp);
}

static const struct kernel_param_ops fate_loss_response_ops = {
	.set = fate_loss_response_set,
	.get = param_get_uint,
};

module_param_cb(loss_response, &fate_loss_response_ops, &loss_response, 0644);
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
static u32 fate_reduction_q20(u32 alpha_q10, u32 beta)
{
	u64 num = alpha_q10;
	u64 alpha_pow_q10 = FATE_MAX_ALPHA;

	while (beta--)
		alpha_pow_q10 = div_u64(alpha_pow_q10 * num, FATE_MAX_ALPHA);

	/* alpha^beta / 2 in Q20 */
	return min_t(u64, (alpha_pow_q10 << 10) >> 1, 1U << 20);
}

static void fate_reset(const struct tcp_sock *tp,
			  struct fate *ca)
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
static void fate_update_alpha(struct sock *sk, u32 flags)
{
	const struct tcp_sock *tp = tcp_sk(sk);
	struct fate *ca = inet_csk_ca(sk);

	/* Expired RTT */
	if (!before(tp->snd_una, ca->next_seq)) {
		u32 delivered = tp->delivered - ca->old_delivered;
		u32 delivered_ce = tp->delivered_ce - ca->old_delivered_ce;
		u32 alpha = ca->dctcp_alpha;

		alpha -= min_not_zero(alpha, alpha >> FATE_SHIFT_G);
		if (delivered_ce) {
			delivered_ce <<= (10 - FATE_SHIFT_G);
			delivered_ce /= max(1U, delivered);
			alpha = min(alpha + delivered_ce, FATE_MAX_ALPHA);
		}
		WRITE_ONCE(ca->dctcp_alpha, alpha);
		fate_reset(tp, ca);
	}
}

static void fate_react_to_congestion(struct sock *sk)
{
	struct tcp_sock *tp = tcp_sk(sk);
	struct fate *ca = inet_csk_ca(sk);
	u32 alpha_q10 = READ_ONCE(ca->dctcp_alpha);
	u32 beta = fate_select_beta(ca, tp, alpha_q10);
	u32 cwnd = tcp_snd_cwnd(tp);
	u32 cut = (u32)(((u64)cwnd * fate_reduction_q20(alpha_q10, beta)) >> 20);

	tp->snd_ssthresh = max_t(u32, cwnd - cut, 2U);
}

/* Same as Linux DCTCP's dctcp_react_to_loss(). */
static void fate_react_to_loss(struct sock *sk)
{
	struct tcp_sock *tp = tcp_sk(sk);
	struct fate *ca = inet_csk_ca(sk);

	ca->loss_cwnd = tcp_snd_cwnd(tp);
	tp->snd_ssthresh = max(tcp_snd_cwnd(tp) >> 1U, 2U);
}

static void fate_state(struct sock *sk, u8 new_state)
{
	if (new_state != TCP_CA_Recovery)
		return;

	if (READ_ONCE(loss_response) == FATE_LOSS_HALVE) {
		/* The core has already called ssthresh() (alpha-based); override it. */
		if (new_state != inet_csk(sk)->icsk_ca_state)
			fate_react_to_loss(sk);
		return;
	}

	fate_react_to_congestion(sk);
}

static void fate_cwnd_event(struct sock *sk, enum tcp_ca_event ev)
{
	struct tcp_sock *tp = tcp_sk(sk);
	struct fate *ca = inet_csk_ca(sk);

	switch (ev) {
	case CA_EVENT_ECN_IS_CE:
	case CA_EVENT_ECN_NO_CE:
		fate_ece_ack_update(sk, ev, &ca->prior_rcv_nxt, &ca->ce_state);
		break;
	case CA_EVENT_LOSS:
		if (READ_ONCE(loss_response) == FATE_LOSS_HALVE)
			fate_react_to_loss(sk);
		else
			ca->loss_cwnd = tcp_snd_cwnd(tp);
		break;
	default:
		break;
	}
}

static u32 fate_ssthresh(struct sock *sk)
{
	struct fate *ca = inet_csk_ca(sk);

	ca->loss_cwnd = tcp_snd_cwnd(tcp_sk(sk));
	fate_react_to_congestion(sk);
	return tcp_sk(sk)->snd_ssthresh;
}

static u32 fate_undo_cwnd(struct sock *sk)
{
	const struct fate *ca = inet_csk_ca(sk);

	if (READ_ONCE(loss_response) == FATE_LOSS_HALVE)
		return max(tcp_snd_cwnd(tcp_sk(sk)), ca->loss_cwnd);	/* dctcp_cwnd_undo() */
	return tcp_reno_undo_cwnd(sk);
}

static void fate_init(struct sock *sk)
{
	struct fate *ca = inet_csk_ca(sk);
	struct tcp_sock *tp = tcp_sk(sk);

	/* No ECN negotiated: behave as Reno. The core sets ECT for NEEDS_ECN
	 * algorithms during the handshake, so clear it again (as dctcp_init does).
	 */
	if (!FATE_ECN_NEGOTIATED(tp) && sk->sk_state != TCP_LISTEN &&
	    sk->sk_state != TCP_CLOSE) {
		inet_csk(sk)->icsk_ca_ops = &fate_reno;
		INET_ECN_dontxmit(sk);
		return;
	}

	ca->prior_rcv_nxt = tp->rcv_nxt;
	ca->dctcp_alpha = FATE_MAX_ALPHA;
	ca->loss_cwnd = 0;
	ca->ce_state = 0;
	ca->demoted = false;
	fate_classify(sk, ca);
	fate_reset(tp, ca);
}

static size_t fate_get_info(struct sock *sk, u32 ext, int *attr,
			       union tcp_cc_info *info)
{
	const struct fate *ca = inet_csk_ca(sk);

	if (ext & (1 << (INET_DIAG_DCTCPINFO - 1))) {
		*attr = INET_DIAG_DCTCPINFO;
		info->dctcp.dctcp_enabled = 1;
		info->dctcp.dctcp_ce_state = ca->ce_state;
		info->dctcp.dctcp_alpha = ca->dctcp_alpha;
		/* Repurposed for per-flow verification: current class (1 = short);
		 * ab_tot bit0 = class came from SO_MARK, bit1 = demoted.
		 */
		info->dctcp.dctcp_ab_ecn = ca->is_short;
		info->dctcp.dctcp_ab_tot = ca->class_from_mark | (ca->demoted << 1);
		return sizeof(info->dctcp);
	}

	return 0;
}

static struct tcp_congestion_ops fate __read_mostly = {
	.init		= fate_init,
	.in_ack_event	= fate_update_alpha,
	.cwnd_event	= fate_cwnd_event,
	.ssthresh	= fate_ssthresh,
	.cong_avoid	= tcp_reno_cong_avoid,
	.undo_cwnd	= fate_undo_cwnd,
	.set_state	= fate_state,
	.get_info	= fate_get_info,
	.name		= "fate",
	.owner		= THIS_MODULE,
	.flags		= TCP_CONG_NEEDS_ECN,
};

/* Fallback when ECN was not negotiated for the connection: plain Reno. */
static struct tcp_congestion_ops fate_reno __read_mostly = {
	.ssthresh	= tcp_reno_ssthresh,
	.cong_avoid	= tcp_reno_cong_avoid,
	.undo_cwnd	= tcp_reno_undo_cwnd,
	.get_info	= fate_get_info,
	.name		= "fate-reno",
	.owner		= THIS_MODULE,
};

static int __init fate_register(void)
{
	BUILD_BUG_ON(sizeof(struct fate) > ICSK_CA_PRIV_SIZE);
	pr_info("tcp_fate: per-socket state %zu of %zu bytes (ICSK_CA_PRIV_SIZE)\n",
		sizeof(struct fate), (size_t)ICSK_CA_PRIV_SIZE);
	return tcp_register_congestion_control(&fate);
}

static void __exit fate_unregister(void)
{
	tcp_unregister_congestion_control(&fate);
}

module_init(fate_register);
module_exit(fate_unregister);

MODULE_AUTHOR("fadctcp-kernel contributors");
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("FATE: prediction-assisted flow-aware DCTCP (class via SO_MARK)");
MODULE_VERSION("1.0");
