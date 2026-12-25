// The mark tools/engine_source.py looks for; see there. The header is written
// by every build.
#include "sourcemark.h"
#if __has_include("mq_source_mark.h")
#include "mq_source_mark.h"
#else
#define MQ_SOURCE_MARK "maqamusic-source:unknown"
#endif
namespace mq {
const char* sourceMark() {
    static const char mark[] = MQ_SOURCE_MARK;
    return mark + sizeof("maqamusic-source:") - 1;
}
}  // namespace mq
