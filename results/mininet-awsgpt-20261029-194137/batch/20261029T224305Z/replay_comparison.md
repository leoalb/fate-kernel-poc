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
| <1 KB | dctcp | 312 | 5.5 | 3.5 | 66 | 5.5 |
| <1 KB | fadctcp | 312 | 5.5 | 3.5 | 66 | 5.5 |
| <1 KB | fate | 312 | 5.5 | 3.5 | 67 | 5.5 |
| <1 KB | oasis | 312 | 5.5 | 3.5 | 67 | 5.5 |
| 1 KB-100 KiB | dctcp | 224 | 33.5 | 14.7 | 556 | 16.9 |
| 1 KB-100 KiB | fadctcp | 224 | 33.3 | 15.2 | 557 | 16.7 |
| 1 KB-100 KiB | fate | 224 | 33.4 | 14.7 | 558 | 16.8 |
| 1 KB-100 KiB | oasis | 224 | 33.5 | 14.9 | 557 | 16.9 |
| 100 KiB-1.4 MB | dctcp | 1273 | 2185.8 | 79.6 | 13808 | 120.4 |
| 100 KiB-1.4 MB | fadctcp | 1273 | 2182.1 | 76.9 | 13817 | 120.1 |
| 100 KiB-1.4 MB | fate | 1273 | 2186.9 | 81.7 | 13814 | 120.5 |
| 100 KiB-1.4 MB | oasis | 1273 | 2187.6 | 81.4 | 13812 | 120.5 |
| 1.4-10 MB | dctcp | 60 | 11301.9 | 12195.3 | 17695 | 170.8 |
| 1.4-10 MB | fadctcp | 60 | 11286.1 | 12206.5 | 17623 | 170.6 |
| 1.4-10 MB | fate | 60 | 11302.4 | 12248.0 | 17595 | 170.9 |
| 1.4-10 MB | oasis | 60 | 11302.0 | 12229.0 | 17694 | 170.8 |
| >=10 MB | dctcp | 14 | 18503.4 | 18597.9 | 22074 | 40.6 |
| >=10 MB | fadctcp | 14 | 18481.2 | 18583.1 | 22045 | 40.6 |
| >=10 MB | fate | 14 | 18492.9 | 18575.8 | 22089 | 40.6 |
| >=10 MB | oasis | 14 | 18492.6 | 18570.8 | 22117 | 40.6 |

Paired relative change vs DCTCP, per-run mean FCT / mean slowdown (negative = faster), 95 % t-interval:

| bucket | protocol | n seeds | mean FCT | mean slowdown |
|---|---|---|---|---|
| <1 KB | fadctcp | 9 | +0.1% ±0.6 | +0.1% ±0.6 |
| <1 KB | fate | 9 | +0.0% ±0.6 | +0.0% ±0.6 |
| <1 KB | oasis | 9 | -0.0% ±0.5 | -0.0% ±0.5 |
| 1 KB-100 KiB | fadctcp | 9 | -1.0% ±1.5 | -1.2% ±1.2 |
| 1 KB-100 KiB | fate | 9 | -0.6% ±2.0 | -0.4% ±1.8 |
| 1 KB-100 KiB | oasis | 9 | -0.1% ±1.1 | +0.1% ±0.9 |
| 100 KiB-1.4 MB | fadctcp | 9 | -1.0% ±1.5 | -1.1% ±1.5 |
| 100 KiB-1.4 MB | fate | 9 | +0.0% ±0.1 | +0.0% ±0.1 |
| 100 KiB-1.4 MB | oasis | 9 | -0.0% ±0.2 | -0.0% ±0.2 |
| 1.4-10 MB | fadctcp | 9 | -0.2% ±0.2 | -0.3% ±0.3 |
| 1.4-10 MB | fate | 9 | -0.0% ±0.2 | -0.0% ±0.2 |
| 1.4-10 MB | oasis | 9 | +0.0% ±0.1 | +0.0% ±0.2 |
| >=10 MB | fadctcp | 9 | -0.1% ±0.1 | -0.1% ±0.1 |
| >=10 MB | fate | 9 | -0.1% ±0.1 | -0.0% ±0.2 |
| >=10 MB | oasis | 9 | -0.0% ±0.1 | -0.0% ±0.1 |

FATE classification of the replayed flows (from their own telemetry): 16943 flows, long predicted short 87 (0.51 % of all), short predicted long 294 (1.74 %), SO_MARK failures 0
