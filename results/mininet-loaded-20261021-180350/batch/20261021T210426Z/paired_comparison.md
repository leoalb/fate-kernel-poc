seeds per protocol: dctcp=3, fadctcp=3, fate=3, oasis=3, tcp=3

| protocol | flows done (mean) | bad CC | queue mean / max (pkts) | afct_short_ms | median_short_ms | p95_short_ms | p99_short_ms | afct_long_s | thr_long_mbps |
|---|---|---|---|---|---|---|---|---|---|
| dctcp | 612 | 0 | 3.3 / 87 | 68.7 | 39.3 | 171 | 439 | 2.1 | 22.2 |
| fadctcp | 612 | 0 | 3.5 / 77 | 70.1 | 42.5 | 202 | 404 | 2.1 | 22.8 |
| fate | 609 | 0 | 3.4 / 75 | 70.5 | 39.7 | 209 | 433 | 2.11 | 22 |
| oasis | 612 | 0 | 3.5 / 84 | 72.2 | 42.2 | 201 | 467 | 2.05 | 22.7 |
| tcp | 612 | 879 | 1.0 / 47 | 1.84e+03 | 571 | 6.97e+03 | 1.5e+04 | 6.1 | 22.1 |

Relative change vs DCTCP (negative = faster / lower), mean over paired seeds, 95 % CI:

| protocol | n | afct_short_ms | median_short_ms | p95_short_ms | p99_short_ms | afct_long_s | thr_long_mbps |
|---|---|---|---|---|---|---|---|
| fadctcp | 3 | +2.8% ±43.9 | +8.3% ±31.2 | +18.1% ±55.4 | -3.2% ±123.2 | +0.7% ±31.1 | +3.0% ±18.7 |
| fate | 3 | +1.9% ±55.0 | +0.7% ±23.9 | +17.0% ±86.1 | -3.9% ±100.6 | +0.4% ±4.2 | -1.1% ±6.0 |
| oasis | 3 | +6.8% ±75.9 | +7.5% ±39.2 | +18.5% ±88.5 | +15.6% ±181.9 | -2.1% ±19.4 | +2.2% ±17.2 |
| tcp | 3 | +2661.3% ±3149.1 | +1402.2% ±3608.7 | +4047.5% ±3913.2 | +3754.1% ±5896.9 | +191.8% ±41.8 | -1.8% ±71.6 |

Per-seed AFCT short change vs baseline (%):
  fadctcp   s42:+20.5  s43:+2.6  s44:-14.8
  fate      s42:+9.3  s43:+19.3  s44:-23.1
  oasis     s42:+39.5  s43:+1.7  s44:-21.0
  tcp       s42:+4096.3  s43:+2198.0  s44:+1689.7
