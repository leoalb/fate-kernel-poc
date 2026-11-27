seeds per protocol: dctcp=10, fadctcp=10, fate=10, oasis=10

| protocol | flows done (mean) | bad CC | queue mean / max (pkts) | afct_short_ms | median_short_ms | p95_short_ms | p99_short_ms | afct_long_s | thr_long_mbps |
|---|---|---|---|---|---|---|---|---|---|
| dctcp | 612 | 0 | 3.5 / 85 | 70.4 | 39.8 | 204 | 435 | 1.97 | 23.1 |
| fadctcp | 612 | 0 | 3.9 / 87 | 74.8 | 41.9 | 241 | 479 | 2 | 22.8 |
| fate | 612 | 0 | 3.5 / 83 | 69.7 | 40.3 | 213 | 397 | 1.99 | 22.9 |
| oasis | 612 | 0 | 3.6 / 100 | 69.7 | 39 | 207 | 406 | 1.99 | 23 |

Relative change vs FA-DCTCP (negative = faster / lower), mean over paired seeds, 95 % CI:

| protocol | n | afct_short_ms | median_short_ms | p95_short_ms | p99_short_ms | afct_long_s | thr_long_mbps |
|---|---|---|---|---|---|---|---|
| dctcp | 10 | -5.4% ±5.4 | -4.4% ±6.2 | -10.0% ±15.4 | -8.2% ±17.9 | -1.4% ±0.9 | +1.3% ±1.1 |
| fate | 10 | -6.6% ±4.9 | -3.1% ±5.3 | -8.3% ±10.9 | -17.0% ±15.6 | -0.2% ±1.0 | +0.4% ±1.1 |
| oasis | 10 | -6.3% ±7.9 | -6.4% ±4.8 | -6.9% ±18.5 | -14.5% ±19.9 | -0.5% ±1.5 | +0.6% ±1.5 |

Per-seed AFCT short change vs baseline (%):
  dctcp     s42:-4.1  s43:-11.3  s44:-4.7  s45:+1.7  s46:-7.5  s47:-8.2  s48:-13.5  s49:-6.6  s50:+12.0  s51:-12.1
  fate      s42:-7.4  s43:-8.3  s44:+0.9  s45:+3.1  s46:-0.2  s47:-10.9  s48:-18.8  s49:-8.7  s50:-2.7  s51:-12.5
  oasis     s42:-1.9  s43:-4.1  s44:-3.9  s45:-3.3  s46:+2.0  s47:-15.8  s48:-29.3  s49:-9.0  s50:+12.2  s51:-9.7
