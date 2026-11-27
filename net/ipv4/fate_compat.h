/* SPDX-License-Identifier: GPL-2.0 */
/*
 * Kernel-version compatibility helpers shared by the FA-DCTCP, OASIS and FATE
 * congestion-control modules. Supports Linux 5.15 up to 7.0.
 */
#ifndef _FATE_COMPAT_H
#define _FATE_COMPAT_H

#include <linux/version.h>
#include <net/tcp.h>

/* tcp_snd_cwnd() accessor was added in 5.18. */
#if LINUX_VERSION_CODE < KERNEL_VERSION(5, 18, 0)
static inline u32 tcp_snd_cwnd(const struct tcp_sock *tp)
{
	return tp->snd_cwnd;
}
#endif

/*
 * TCP_ECN_OK was replaced by TCP_ECN_MODE_* flags (AccECN rework). Detect by
 * macro instead of version so distribution backports keep working.
 */
#ifdef TCP_ECN_MODE_ANY
#define FATE_ECN_NEGOTIATED(tp)	(!!tcp_ecn_mode_any(tp))
#else
#define FATE_ECN_NEGOTIATED(tp)	(!!((tp)->ecn_flags & TCP_ECN_OK))
#endif

/*
 * DCTCP receiver-side CE state machine (same logic as net/ipv4/tcp_dctcp.h,
 * which is not an installed header). It is driven by CA_EVENT_ECN_IS_CE /
 * CA_EVENT_ECN_NO_CE, which the core only delivers to congestion controls
 * that set TCP_CONG_NEEDS_ECN. Without it the receiver falls back to
 * RFC 3168 "ECE until CWR" and the sender's alpha is inflated.
 */
static inline void fate_ece_ack_cwr(struct sock *sk, u32 ce_state)
{
	struct tcp_sock *tp = tcp_sk(sk);

	if (ce_state == 1)
		tp->ecn_flags |= TCP_ECN_DEMAND_CWR;
	else
		tp->ecn_flags &= ~TCP_ECN_DEMAND_CWR;
}

static inline void fate_ece_ack_update(struct sock *sk, enum tcp_ca_event evt,
				       u32 *prior_rcv_nxt, u32 *ce_state)
{
	u32 new_ce_state = (evt == CA_EVENT_ECN_IS_CE) ? 1 : 0;

	if (*ce_state != new_ce_state) {
		/* CE state changed: ACK immediately, first flushing a delayed
		 * ACK that still reflects the previous CE state.
		 */
		if (inet_csk(sk)->icsk_ack.pending & ICSK_ACK_TIMER) {
			fate_ece_ack_cwr(sk, *ce_state);
#ifdef TCP_ECN_MODE_ANY
			__tcp_send_ack(sk, *prior_rcv_nxt, 0);
#else
			__tcp_send_ack(sk, *prior_rcv_nxt);
#endif
		}
		inet_csk(sk)->icsk_ack.pending |= ICSK_ACK_NOW;
	}
	*prior_rcv_nxt = tcp_sk(sk)->rcv_nxt;
	*ce_state = new_ce_state;
	fate_ece_ack_cwr(sk, new_ce_state);
}

#endif /* _FATE_COMPAT_H */
