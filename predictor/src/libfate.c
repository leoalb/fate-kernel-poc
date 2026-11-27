// SPDX-License-Identifier: GPL-2.0
/*
 * libfate - compiled XGBoost forest + SO_MARK hand-off for the FATE kernel
 * module. No dependencies beyond libc and libm.
 */
#include <errno.h>
#include <math.h>
#include <sys/socket.h>
#include <stdint.h>

#include "libfate.h"

#ifndef SO_MARK
#define SO_MARK 36
#endif

unsigned int fate_num_features(void)
{
	return FATE_NUM_FEATURES;
}

float fate_predict_proba(const float *x)
{
	float margin = 0.0f;
	unsigned int t;

	for (t = 0; t < FATE_NUM_TREES; t++) {
		const struct fate_node *base = &fate_nodes[fate_tree_root[t]];
		const struct fate_node *n = base;

		while (n->feat != FATE_LEAF_FEATURE) {
			float v = x[n->feat];
			/* XGBoost: v < thr goes left; missing follows default. */
			int go_left = (v != v) ? n->dleft : (v < n->thr);

			n = base + (go_left ? n->left : n->right);
		}
		margin += n->thr;
	}
	margin += FATE_BASE_MARGIN;
	return 1.0f / (1.0f + expf(-margin));
}

unsigned int fate_predict_class(const float *x, float threshold)
{
	return fate_predict_proba(x) > threshold ? FATE_CLASS_LONG : FATE_CLASS_SHORT;
}

int fate_set_socket_class(int fd, unsigned int cls)
{
	socklen_t len = sizeof(unsigned int);
	unsigned int mark = 0;

	if (getsockopt(fd, SOL_SOCKET, SO_MARK, &mark, &len) < 0)
		mark = 0;
	mark = (mark & ~FATE_CLASS_MASK) | (cls & FATE_CLASS_MASK);
	return setsockopt(fd, SOL_SOCKET, SO_MARK, &mark, sizeof(mark));
}

unsigned int fate_classify_socket(int fd, const float *x, float threshold)
{
	unsigned int cls = fate_predict_class(x, threshold);

	if (fate_set_socket_class(fd, cls) < 0)
		return 0;
	return cls;
}
