// SPDX-License-Identifier: GPL-2.0
/*
 * Per-flow inference latency of the compiled FATE predictor.
 *
 *   predictor_bench rows_test.f32 [repetitions] > latency.csv-ish summary
 *
 * Each call is timed individually with CLOCK_MONOTONIC. The cost of the timer
 * itself is measured the same way (empty region) and reported so it can be
 * subtracted. Rows are visited in random order to avoid a warm-branch bias
 * from replaying identical consecutive vectors.
 */
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

#include "libfate.h"

static inline uint64_t now_ns(void)
{
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (uint64_t)ts.tv_sec * 1000000000ull + ts.tv_nsec;
}

static int cmp_u32(const void *a, const void *b)
{
	uint32_t x = *(const uint32_t *)a, y = *(const uint32_t *)b;

	return (x > y) - (x < y);
}

static void report(const char *name, uint32_t *v, size_t n)
{
	double sum = 0;
	size_t i;

	qsort(v, n, sizeof(*v), cmp_u32);
	for (i = 0; i < n; i++)
		sum += v[i];
	printf("%-28s n=%zu mean=%.0f p50=%u p90=%u p99=%u p99.9=%u max=%u (ns)\n",
	       name, n, sum / n, v[n / 2], v[n * 9 / 10], v[n * 99 / 100],
	       v[n * 999 / 1000], v[n - 1]);
}

int main(int argc, char **argv)
{
	const char *path = argc > 1 ? argv[1] : "data/rows_test.f32";
	size_t reps = argc > 2 ? strtoul(argv[2], NULL, 10) : 1;
	FILE *f = fopen(path, "rb");
	size_t nrows, n, i, r;
	float *X;
	uint32_t *lat, *empty;
	uint64_t t0, t1, tot0, tot1;
	volatile float sink = 0;
	unsigned int *order;

	if (!f) { perror(path); return 1; }
	fseek(f, 0, SEEK_END);
	nrows = ftell(f) / (FATE_NUM_FEATURES * sizeof(float));
	rewind(f);
	X = malloc(nrows * FATE_NUM_FEATURES * sizeof(float));
	if (fread(X, sizeof(float) * FATE_NUM_FEATURES, nrows, f) != nrows) return 1;
	fclose(f);

	n = nrows * reps;
	lat = malloc(n * sizeof(*lat));
	empty = malloc(n * sizeof(*empty));
	order = malloc(n * sizeof(*order));
	srand(42);
	for (i = 0; i < n; i++)
		order[i] = rand() % nrows;

	for (i = 0; i < 20000; i++)	/* warm-up */
		sink += fate_predict_proba(X + (size_t)order[i % n] * FATE_NUM_FEATURES);

	for (i = 0; i < n; i++) {
		t0 = now_ns(); t1 = now_ns();
		empty[i] = (uint32_t)(t1 - t0);
	}
	for (i = 0; i < n; i++) {
		const float *x = X + (size_t)order[i] * FATE_NUM_FEATURES;

		t0 = now_ns();
		sink += fate_predict_proba(x);
		t1 = now_ns();
		lat[i] = (uint32_t)(t1 - t0);
	}
	/* Throughput without per-call timers. */
	tot0 = now_ns();
	for (r = 0; r < n; r++)
		sink += fate_predict_proba(X + (size_t)order[r] * FATE_NUM_FEATURES);
	tot1 = now_ns();

	printf("rows=%zu features=%d trees=%d nodes=%d node_table=%zu KiB\n",
	       nrows, FATE_NUM_FEATURES, FATE_NUM_TREES, FATE_NUM_NODES,
	       (size_t)FATE_NUM_NODES * sizeof(struct fate_node) / 1024);
	report("timer overhead (empty)", empty, n);
	report("fate_predict_proba", lat, n);
	printf("untimed mean per call: %.0f ns  (%.2f M predictions/s)\n",
	       (double)(tot1 - tot0) / n, n * 1e3 / (double)(tot1 - tot0));
	(void)sink;
	return 0;
}
