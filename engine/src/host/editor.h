// A top-level window around a plug-in's own view. Lives on the main thread of
// the process that hosts the plug-in. Outside Windows there is none.
#pragma once
#include <functional>
#include <memory>
#include <string>

namespace mq::host {

class EditorWindow {
public:
    std::function<void()> onClose;                      // user closed it; the window still exists
    std::function<void(int& w, int& h)> onSizing;       // may adjust the wished client size
    std::function<void(int w, int h)> onSized;          // new client size, in pixels
    virtual ~EditorWindow() = default;
    virtual void* handle() = 0;                         // HWND to put the view into
    virtual double scale() const = 0;                   // 1 = 96 dpi
    virtual void setClientSize(int w, int h) = 0;
    virtual void show() = 0;                            // brings it to the front and gives the view the focus
    static std::unique_ptr<EditorWindow> create(const std::string& title, int w, int h, bool resizable);
};
void pumpMessages();

}  // namespace mq::host
