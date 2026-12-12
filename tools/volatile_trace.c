/* Runtime of tools/volatile_trace.py: each volatile access is folded into an
 * FNV-1a hash and counted; at exit, the count, hash and first accesses go to
 * $VOLATILE_TRACE. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#define SHOWN 256

static const char *const kinds[] = {"load", "store", "memcpy", "memmove",
                                    "memset"};
static uint64_t count, hash = 1469598103934665603ULL;
static char shown[SHOWN][64];

static void fold(uint64_t x) {
  for (int i = 0; i < 8; i++) {
    hash ^= (x >> (8 * i)) & 0xff;
    hash *= 1099511628211ULL;
  }
}

void __vlog(int32_t op, const char *tag, uint64_t bits) {
  fold((uint64_t)op);
  for (const char *c = tag; *c; c++)
    fold((uint64_t)(unsigned char)*c);
  fold(bits);
  if (count < SHOWN)
    snprintf(shown[count], sizeof shown[count], "%s %s %llx", kinds[op], tag,
             (unsigned long long)bits);
  count++;
}

static void done(void) {
  const char *path = getenv("VOLATILE_TRACE");
  FILE *f = fopen(path ? path : "volatile.trace", "w");
  if (!f)
    return;
  fprintf(f, "%llu %016llx\n", (unsigned long long)count,
          (unsigned long long)hash);
  for (uint64_t i = 0; i < count && i < SHOWN; i++)
    fprintf(f, "%s\n", shown[i]);
  fclose(f);
}

__attribute__((constructor)) static void start(void) { atexit(done); }
