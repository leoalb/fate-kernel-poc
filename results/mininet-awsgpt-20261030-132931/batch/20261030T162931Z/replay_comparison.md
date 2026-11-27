protocols: ['dctcp', 'fadctcp', 'fate']; seeds with all protocols: [42, 43, 44]

Replay windows (identical for every protocol of a seed):

| seed | window / run | flows | long-label | offered Mbit/s | dropped >cap | CC check bad (all protocols) |
|---|---|---|---|---|---|---|
| 42 | pid5725 | 1782 | 1204 | 10.12 | 0 | 0 |
| 43 | pid67168 | 1875 | 1495 | 10.33 | 0 | 0 |
| 44 | pid82447 | 1822 | 1408 | 10.3 | 0 | 0 |

Per size bucket, mean over seeds (flows per run, mean FCT in ms, p99 FCT in ms, mean slowdown):

| bucket | protocol | flows/run | mean FCT | median FCT | p99 FCT | mean slowdown |
|---|---|---|---|---|---|---|
| <1 KB | dctcp | 321 | 5.8 | 3.5 | 139 | 5.7 |
| <1 KB | fadctcp | 321 | 5.8 | 3.5 | 140 | 5.7 |
| <1 KB | fate | 321 | 5.8 | 3.5 | 140 | 5.7 |
| 1 KB-100 KiB | dctcp | 136 | 103.4 | 19.8 | 1430 | 32.1 |
| 1 KB-100 KiB | fadctcp | 136 | 104.0 | 20.5 | 1430 | 32.3 |
| 1 KB-100 KiB | fate | 136 | 103.8 | 19.6 | 1430 | 32.2 |
| 100 KiB-1.4 MB | dctcp | 1296 | 5707.9 | 186.0 | 29134 | 107.2 |
| 100 KiB-1.4 MB | fadctcp | 1296 | 5709.1 | 187.1 | 29151 | 107.2 |
| 100 KiB-1.4 MB | fate | 1296 | 5710.4 | 186.8 | 29141 | 107.3 |
| 1.4-10 MB | dctcp | 60 | 27832.2 | 29267.6 | 46941 | 151.8 |
| 1.4-10 MB | fadctcp | 60 | 27843.8 | 29263.6 | 46967 | 151.9 |
| 1.4-10 MB | fate | 60 | 27872.2 | 29285.6 | 47012 | 152.0 |
| >=10 MB | dctcp | 13 | 51225.9 | 53794.3 | 61263 | 36.4 |
| >=10 MB | fadctcp | 13 | 51237.9 | 53798.7 | 61315 | 36.4 |
| >=10 MB | fate | 13 | 51192.0 | 53794.0 | 61262 | 36.4 |

Paired relative change vs DCTCP, per-run mean FCT / mean slowdown (negative = faster), 95 % t-interval:

| bucket | protocol | n seeds | mean FCT | mean slowdown |
|---|---|---|---|---|
| <1 KB | fadctcp | 3 | +0.1% ±0.8 | +0.1% ±0.8 |
| <1 KB | fate | 3 | -0.0% ±1.6 | -0.0% ±1.6 |
| 1 KB-100 KiB | fadctcp | 3 | +1.0% ±4.0 | +0.9% ±4.1 |
| 1 KB-100 KiB | fate | 3 | +0.3% ±2.2 | +0.2% ±1.3 |
| 100 KiB-1.4 MB | fadctcp | 3 | -0.0% ±0.1 | +0.0% ±0.1 |
| 100 KiB-1.4 MB | fate | 3 | +0.1% ±0.2 | +0.1% ±0.2 |
| 1.4-10 MB | fadctcp | 3 | +0.0% ±0.4 | +0.0% ±0.4 |
| 1.4-10 MB | fate | 3 | +0.2% ±0.3 | +0.1% ±0.3 |
| >=10 MB | fadctcp | 3 | +0.0% ±0.1 | +0.0% ±0.1 |
| >=10 MB | fate | 3 | -0.1% ±0.2 | -0.0% ±0.2 |

FATE classification of the replayed flows (from their own telemetry): 5479 flows, long predicted short 17 (0.31 % of all), short predicted long 66 (1.20 %), SO_MARK failures 0
