protocols: ['dctcp', 'fadctcp', 'fate', 'oasis']; seeds with all protocols: [42, 43, 44, 45, 46, 47, 48, 49]

Replay windows (identical for every protocol of a seed):

| seed | window start (trace s) | flows | long-label | offered Mbit/s | dropped >cap | CC check bad (all protocols) |
|---|---|---|---|---|---|---|
| 42 | 190 | 1032 | 603 | 94.29 | 1 | 0 |
| 43 | 140 | 933 | 533 | 90.37 | 3 | 0 |
| 44 | 120 | 937 | 557 | 86.24 | 3 | 0 |
| 45 | 100 | 685 | 356 | 61.07 | 5 | 0 |
| 46 | 150 | 938 | 556 | 87.94 | 6 | 0 |
| 47 | 160 | 933 | 533 | 86.65 | 4 | 0 |
| 48 | 130 | 942 | 542 | 86.45 | 1 | 0 |
| 49 | 110 | 805 | 450 | 75.44 | 2 | 0 |

Per size bucket, mean over seeds (flows per run, mean FCT in ms, p99 FCT in ms, mean slowdown):

| bucket | protocol | flows/run | mean FCT | median FCT | p99 FCT | mean slowdown |
|---|---|---|---|---|---|---|
| <1 KB | dctcp | 341 | 8.2 | 6.0 | 71 | 8.0 |
| <1 KB | fadctcp | 341 | 8.6 | 6.1 | 76 | 8.4 |
| <1 KB | fate | 341 | 8.4 | 6.2 | 70 | 8.2 |
| <1 KB | oasis | 341 | 8.4 | 6.0 | 74 | 8.2 |
| 1 KB-100 KiB | dctcp | 43 | 11.8 | 6.6 | 82 | 7.5 |
| 1 KB-100 KiB | fadctcp | 43 | 12.0 | 6.7 | 86 | 7.7 |
| 1 KB-100 KiB | fate | 43 | 12.1 | 6.7 | 90 | 7.6 |
| 1 KB-100 KiB | oasis | 43 | 12.0 | 6.6 | 89 | 7.8 |
| 100 KiB-1.4 MB | dctcp | 212 | 431.2 | 341.5 | 1640 | 7.5 |
| 100 KiB-1.4 MB | fadctcp | 212 | 395.2 | 297.0 | 1594 | 7.0 |
| 100 KiB-1.4 MB | fate | 212 | 430.6 | 338.1 | 1638 | 7.5 |
| 100 KiB-1.4 MB | oasis | 212 | 431.6 | 340.9 | 1631 | 7.5 |
| 1.4-10 MB | dctcp | 304 | 1936.7 | 1562.5 | 6363 | 6.9 |
| 1.4-10 MB | fadctcp | 304 | 1918.0 | 1528.3 | 6242 | 6.7 |
| 1.4-10 MB | fate | 304 | 1937.0 | 1569.1 | 6375 | 6.9 |
| 1.4-10 MB | oasis | 304 | 1938.5 | 1563.1 | 6414 | 6.9 |
| >=10 MB | dctcp | 1 | 13263.4 | 12805.4 | 18931 | 9.9 |
| >=10 MB | fadctcp | 1 | 13437.3 | 13204.7 | 18942 | 10.0 |
| >=10 MB | fate | 1 | 13235.4 | 12948.1 | 18937 | 9.8 |
| >=10 MB | oasis | 1 | 13251.4 | 12753.4 | 18886 | 9.9 |

Paired relative change vs DCTCP, per-run mean FCT / mean slowdown (negative = faster), 95 % t-interval:

| bucket | protocol | n seeds | mean FCT | mean slowdown |
|---|---|---|---|---|
| <1 KB | fadctcp | 8 | +5.1% ±2.4 | +5.2% ±2.3 |
| <1 KB | fate | 8 | +2.5% ±4.7 | +2.6% ±4.7 |
| <1 KB | oasis | 8 | +2.4% ±10.6 | +2.4% ±10.5 |
| 1 KB-100 KiB | fadctcp | 8 | +0.7% ±2.8 | +0.6% ±5.2 |
| 1 KB-100 KiB | fate | 8 | +4.8% ±7.3 | +3.6% ±7.5 |
| 1 KB-100 KiB | oasis | 8 | +3.3% ±18.3 | +3.8% ±19.5 |
| 100 KiB-1.4 MB | fadctcp | 8 | -8.7% ±1.0 | -7.1% ±1.2 |
| 100 KiB-1.4 MB | fate | 8 | -0.2% ±0.9 | -0.3% ±1.2 |
| 100 KiB-1.4 MB | oasis | 8 | +0.2% ±1.2 | +0.4% ±2.0 |
| 1.4-10 MB | fadctcp | 8 | -0.6% ±1.0 | -2.5% ±0.9 |
| 1.4-10 MB | fate | 8 | +0.0% ±0.6 | +0.1% ±0.6 |
| 1.4-10 MB | oasis | 8 | +0.0% ±0.5 | -0.0% ±0.6 |
| >=10 MB | fadctcp | 4 | +1.5% ±0.7 | +1.5% ±0.7 |
| >=10 MB | fate | 4 | -1.0% ±3.1 | -1.0% ±3.1 |
| >=10 MB | oasis | 4 | -0.1% ±1.8 | -0.1% ±1.8 |

FATE classification of the replayed flows (from their own telemetry): 7205 flows, long predicted short 6 (0.08 % of all), short predicted long 28 (0.39 %), SO_MARK failures 0
