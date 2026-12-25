#ifndef _WIN32
#include "host/editor.h"
namespace mq::host {
std::unique_ptr<EditorWindow> EditorWindow::create(const std::string&, int, int, bool) { return nullptr; }
void pumpMessages() {}
}
#endif
