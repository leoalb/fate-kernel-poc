protocols: ['dctcp', 'fadctcp', 'fate', 'oasis']; seeds with all protocols: [42, 43, 44, 45, 46, 47, 48, 49, 50]

Replay windows (identical for every protocol of a seed):

| seed | window / run | flows | long-label | offered Mbit/s | dropped >cap | CC check bad (all protocols) |
|---|---|---|---|---|---|---|
| 42 | pid5725 | 1782 | 1204 | 60.73 | 0 | 0 |
| 43 | pid67168 | 1875 | 1495 | 62.0 | 0 | 0 |
| 44 | pid82447 | 1822 | 1408 | 61.82 | 0 | 0 |
| 45 | pid13124 | 1822 | 1232 | 61.08 | 0 | 0 |
| 46 | pid14545 | 1855 | 1224 | 58.63 | 0 | 0 |
| 47 | pid23033 | 1586 | 1014 | 64.54 | 0 | 0 |
| 48 | pid24402 | 1969 | 1328 | 58.18 | 0 | 0 |
| 49 | pid27223 | 2402 | 1806 | 59.75 | 0 | 0 |
| 50 | pid45626 | 1830 | 1412 | 58.1 | 0 | 0 |

Per size bucket, mean over seeds (flows per run, mean FCT in ms, p99 FCT in ms, mean slowdown):

| bucket | protocol | flows/run | mean FCT | median FCT | p99 FCT | mean slowdown |
|---|---|---|---|---|---|---|
| <1 KB | dctcp | 312 | 5.6 | 3.5 | 67 | 5.5 |
| <1 KB | fadctcp | 312 | 5.6 | 3.5 | 67 | 5.5 |
| <1 KB | fate | 312 | 5.6 | 3.5 | 68 | 5.6 |
| <1 KB | oasis | 312 | 5.5 | 3.5 | 66 | 5.5 |
| 1 KB-100 KiB | dctcp | 224 | 33.6 | 15.2 | 558 | 16.9 |
| 1 KB-100 KiB | fadctcp | 224 | 33.4 | 15.3 | 556 | 16.7 |
| 1 KB-100 KiB | fate | 224 | 33.6 | 15.1 | 551 | 16.9 |
| 1 KB-100 KiB | oasis | 224 | 33.4 | 15.0 | 557 | 16.8 |
| 100 KiB-1.4 MB | dctcp | 1273 | 2186.3 | 79.6 | 13816 | 120.4 |
| 100 KiB-1.4 MB | fadctcp | 1273 | 2182.7 | 77.5 | 13812 | 120.2 |
| 100 KiB-1.4 MB | fate | 1273 | 2188.2 | 79.3 | 13845 | 120.5 |
| 100 KiB-1.4 MB | oasis | 1273 | 2186.8 | 80.5 | 13812 | 120.5 |
| 1.4-10 MB | dctcp | 60 | 11299.6 | 12196.4 | 17606 | 170.8 |
| 1.4-10 MB | fadctcp | 60 | 11280.0 | 12203.3 | 17707 | 170.5 |
| 1.4-10 MB | fate | 60 | 11293.0 | 12194.3 | 17606 | 170.7 |
| 1.4-10 MB | oasis | 60 | 11298.4 | 12218.8 | 17757 | 170.7 |
| >=10 MB | dctcp | 14 | 18494.7 | 18593.7 | 22102 | 40.6 |
| >=10 MB | fadctcp | 14 | 18489.9 | 18627.2 | 22086 | 40.6 |
| >=10 MB | fate | 14 | 18494.8 | 18619.5 | 22075 | 40.6 |
| >=10 MB | oasis | 14 | 18494.1 | 18589.6 | 22180 | 40.6 |

Paired relative change vs DCTCP, per-run mean FCT / mean slowdown (negative = faster), 95 % t-interval:

| bucket | protocol | n seeds | mean FCT | mean slowdown |
|---|---|---|---|---|
| <1 KB | fadctcp | 9 | +0.3% ±0.6 | +0.3% ±0.6 |
| <1 KB | fate | 9 | +1.0% ±0.6 | +1.0% ±0.6 |
| <1 KB | oasis | 9 | -0.2% ±0.4 | -0.2% ±0.4 |
| 1 KB-100 KiB | fadctcp | 9 | -0.9% ±1.4 | -1.0% ±1.4 |
| 1 KB-100 KiB | fate | 9 | -0.1% ±1.2 | +0.3% ±1.2 |
| 1 KB-100 KiB | oasis | 9 | -0.7% ±0.5 | -0.4% ±0.7 |
| 100 KiB-1.4 MB | fadctcp | 9 | -1.0% ±1.5 | -1.1% ±1.5 |
| 100 KiB-1.4 MB | fate | 9 | -0.1% ±0.2 | -0.1% ±0.3 |
| 100 KiB-1.4 MB | oasis | 9 | -0.2% ±0.4 | -0.2% ±0.4 |
| 1.4-10 MB | fadctcp | 9 | -0.2% ±0.2 | -0.3% ±0.3 |
| 1.4-10 MB | fate | 9 | -0.0% ±0.2 | -0.1% ±0.3 |
| 1.4-10 MB | oasis | 9 | +0.0% ±0.2 | +0.0% ±0.3 |
| >=10 MB | fadctcp | 9 | -0.0% ±0.2 | -0.0% ±0.1 |
| >=10 MB | fate | 9 | +0.0% ±0.1 | +0.0% ±0.1 |
| >=10 MB | oasis | 9 | -0.0% ±0.1 | +0.0% ±0.1 |

FATE classification of the replayed flows (from their own telemetry): 16943 flows, long predicted short 87 (0.51 % of all), short predicted long 294 (1.74 %), SO_MARK failures 0
