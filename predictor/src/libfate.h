/* SPDX-License-Identifier: GPL-2.0 */
#ifndef LIBFATE_H
#define LIBFATE_H

#include <stddef.h>
#include <fate_model.h>   /* found through -I$(MODEL_DIR): the model is chosen at build time */

/* Class values carried in SO_MARK; must match net/ipv4/tcp_fate.c. */
#define FATE_CLASS_UNKNOWN	0u
#define FATE_CLASS_LONG		1u
#define FATE_CLASS_SHORT	2u
#define FATE_CLASS_MASK		0x3u

/* Probability above which a flow is classified long (matches the ns-3 traces). */
#define FATE_DEFAULT_THRESHOLD	0.5f

/* Number of features of the compiled model (the row length expected by fate_predict_*). */
unsigned int fate_num_features(void);

/*
 * P(flow is long) for one row of fate_num_features() features, in the model's feature order
 * (fate_feature_names). NaN inputs follow each node's default direction.
 */
float fate_predict_proba(const float *x);

/* fate_predict_proba() thresholded into FATE_CLASS_SHORT / FATE_CLASS_LONG. */
unsigned int fate_predict_class(const float *x, float threshold);

/*
 * Classify and hand the result to the kernel: sets the FATE class bits of
 * SO_MARK on fd, preserving the bits outside FATE_CLASS_MASK. Call before
 * connect(). Returns the class, or 0 with errno set if setsockopt() failed.
 */
unsigned int fate_classify_socket(int fd, const float *x, float threshold);

/* Same hand-off without running the model (for perfect/oracle classes). */
int fate_set_socket_class(int fd, unsigned int cls);

#endif
