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
| <1 KB | dctcp | 312 | 44.7 | 3.6 | 370 | 44.1 |
| <1 KB | fadctcp | 312 | 44.8 | 3.6 | 371 | 44.1 |
| <1 KB | fate | 312 | 44.7 | 3.6 | 372 | 44.1 |
| <1 KB | oasis | 312 | 44.7 | 3.6 | 370 | 44.1 |
| 1 KB-100 KiB | dctcp | 224 | 193.0 | 31.7 | 3161 | 48.4 |
| 1 KB-100 KiB | fadctcp | 224 | 193.0 | 30.9 | 3164 | 48.3 |
| 1 KB-100 KiB | fate | 224 | 193.5 | 31.7 | 3161 | 48.5 |
| 1 KB-100 KiB | oasis | 224 | 193.2 | 32.0 | 3166 | 48.4 |
| 100 KiB-1.4 MB | dctcp | 1273 | 10544.6 | 1805.4 | 54376 | 215.1 |
| 100 KiB-1.4 MB | fadctcp | 1273 | 10542.1 | 1810.7 | 54324 | 215.1 |
| 100 KiB-1.4 MB | fate | 1273 | 10548.2 | 1816.8 | 54366 | 215.2 |
| 100 KiB-1.4 MB | oasis | 1273 | 10546.4 | 1812.9 | 54405 | 215.1 |
| 1.4-10 MB | dctcp | 60 | 45460.1 | 48517.2 | 67827 | 234.9 |
| 1.4-10 MB | fadctcp | 60 | 45467.1 | 48629.0 | 67819 | 235.0 |
| 1.4-10 MB | fate | 60 | 45482.5 | 48695.3 | 67890 | 235.1 |
| 1.4-10 MB | oasis | 60 | 45460.0 | 48627.3 | 67819 | 234.9 |
| >=10 MB | dctcp | 14 | 69491.3 | 69798.0 | 81482 | 51.2 |
| >=10 MB | fadctcp | 14 | 69494.8 | 69777.1 | 81282 | 51.2 |
| >=10 MB | fate | 14 | 69497.5 | 69816.9 | 81321 | 51.2 |
| >=10 MB | oasis | 14 | 69483.0 | 69739.9 | 81221 | 51.2 |

Paired relative change vs DCTCP, per-run mean FCT / mean slowdown (negative = faster), 95 % t-interval:

| bucket | protocol | n seeds | mean FCT | mean slowdown |
|---|---|---|---|---|
| <1 KB | fadctcp | 9 | +0.2% ±0.2 | +0.2% ±0.2 |
| <1 KB | fate | 9 | +0.1% ±0.1 | +0.1% ±0.1 |
| <1 KB | oasis | 9 | +0.1% ±0.2 | +0.1% ±0.2 |
| 1 KB-100 KiB | fadctcp | 9 | -0.0% ±0.3 | -0.2% ±0.4 |
| 1 KB-100 KiB | fate | 9 | +0.4% ±0.4 | +0.4% ±0.6 |
| 1 KB-100 KiB | oasis | 9 | +0.1% ±0.5 | +0.2% ±0.7 |
| 100 KiB-1.4 MB | fadctcp | 9 | -0.1% ±0.1 | -0.1% ±0.1 |
| 100 KiB-1.4 MB | fate | 9 | +0.0% ±0.0 | +0.0% ±0.0 |
| 100 KiB-1.4 MB | oasis | 9 | -0.0% ±0.0 | -0.0% ±0.0 |
| 1.4-10 MB | fadctcp | 9 | +0.0% ±0.1 | +0.0% ±0.1 |
| 1.4-10 MB | fate | 9 | +0.0% ±0.1 | +0.1% ±0.1 |
| 1.4-10 MB | oasis | 9 | -0.0% ±0.0 | -0.0% ±0.0 |
| >=10 MB | fadctcp | 9 | +0.0% ±0.0 | +0.0% ±0.0 |
| >=10 MB | fate | 9 | +0.0% ±0.0 | +0.0% ±0.0 |
| >=10 MB | oasis | 9 | -0.0% ±0.0 | -0.0% ±0.0 |

FATE classification of the replayed flows (from their own telemetry): 16943 flows, long predicted short 87 (0.51 % of all), short predicted long 294 (1.74 %), SO_MARK failures 0
