seeds per protocol: dctcp=10, fadctcp=10, fate=10, oasis=10

| protocol | flows done (mean) | bad CC | queue mean / max (pkts) | afct_short_ms | median_short_ms | p95_short_ms | p99_short_ms | afct_long_s | thr_long_mbps |
|---|---|---|---|---|---|---|---|---|---|
| dctcp | 612 | 0 | 3.5 / 85 | 70.4 | 39.8 | 204 | 435 | 1.97 | 23.1 |
| fadctcp | 612 | 0 | 3.9 / 87 | 74.8 | 41.9 | 241 | 479 | 2 | 22.8 |
| fate | 612 | 0 | 3.5 / 83 | 69.7 | 40.3 | 213 | 397 | 1.99 | 22.9 |
| oasis | 612 | 0 | 3.6 / 100 | 69.7 | 39 | 207 | 406 | 1.99 | 23 |

Relative change vs DCTCP (negative = faster / lower), mean over paired seeds, 95 % CI:

| protocol | n | afct_short_ms | median_short_ms | p95_short_ms | p99_short_ms | afct_long_s | thr_long_mbps |
|---|---|---|---|---|---|---|---|
| fadctcp | 10 | +6.3% ±5.6 | +5.3% ±6.8 | +16.5% ±18.2 | +15.5% ±19.8 | +1.4% ±0.9 | -1.2% ±1.1 |
| fate | 10 | -1.0% ±4.4 | +1.6% ±4.7 | +4.6% ±14.3 | -6.9% ±16.4 | +1.2% ±1.1 | -0.8% ±1.4 |
| oasis | 10 | -0.9% ±5.9 | -1.8% ±3.7 | +5.1% ±20.2 | -6.4% ±14.5 | +0.9% ±1.3 | -0.7% ±1.4 |

Per-seed AFCT short change vs baseline (%):
  fadctcp   s42:+4.3  s43:+12.7  s44:+4.9  s45:-1.7  s46:+8.1  s47:+9.0  s48:+15.6  s49:+7.1  s50:-10.7  s51:+13.8
  fate      s42:-3.5  s43:+3.4  s44:+5.9  s45:+1.4  s46:+7.8  s47:-2.9  s48:-6.1  s49:-2.3  s50:-13.1  s51:-0.4
  oasis     s42:+2.3  s43:+8.1  s44:+0.9  s45:-5.0  s46:+10.2  s47:-8.2  s48:-18.2  s49:-2.5  s50:+0.2  s51:+2.8
