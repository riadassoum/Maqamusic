// Stand-in for the plug-in host, only compiled in when src/host is absent.
#ifndef MQ_HAVE_HOST
#include "host/plugin.h"
namespace mq {
std::unique_ptr<IPlugin> createPlugin(const PluginDesc& d, bool, std::string& err) {
    err = "This engine was built without support for " + d.format + " plug-ins.";
    return nullptr;
}
}  // namespace mq
#endif
