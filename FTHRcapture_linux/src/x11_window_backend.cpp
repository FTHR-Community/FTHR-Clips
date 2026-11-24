#include "backend_x11.h"
#include <xcb/composite.h>
#include <xcb/res.h>
#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <thread>

namespace fthr {
namespace {
using Clock = std::chrono::steady_clock;

template<class T> auto Reply(T* ptr) {
    return std::unique_ptr<T, decltype(&std::free)>(ptr, &std::free);
}

bool OwnerMatches(xcb_connection_t* connection, uint32_t xid) {
    const char* pid = std::getenv("FTHR_X11_PID");
    const char* start = std::getenv("FTHR_X11_START_TIME");
    const char* exe = std::getenv("FTHR_X11_EXE");
    if (!pid || !start || !exe) return false;
    const xcb_res_client_id_spec_t spec{xid, XCB_RES_CLIENT_ID_MASK_LOCAL_CLIENT_PID};
    auto ids = Reply(xcb_res_query_client_ids_reply(connection,
        xcb_res_query_client_ids(connection, 1, &spec), nullptr));
    if (!ids) return false;
    for (auto it = xcb_res_query_client_ids_ids_iterator(ids.get()); it.rem; xcb_res_client_id_value_next(&it)) {
        if (it.data->spec.mask != spec.mask || xcb_res_client_id_value_value_length(it.data) != 1) continue;
        const auto reported = std::to_string(*xcb_res_client_id_value_value(it.data));
        if (reported != pid) return false;
        const auto proc = std::filesystem::path("/proc") / reported;
        std::error_code error;
        if (std::filesystem::read_symlink(proc / "exe", error) != exe || error) return false;
        std::ifstream stat(proc / "stat");
        std::string row, field;
        std::getline(stat, row);
        const auto end = row.rfind(')');
        if (end == std::string::npos) return false;
        std::istringstream fields(row.substr(end + 1));
        for (int i = 3; i <= 22; ++i) if (!(fields >> field)) return false;
        return field == start;
    }
    return false;
}

bool HasBgrLayout(xcb_connection_t* connection, xcb_visualid_t visual) {
    const auto* setup = xcb_get_setup(connection);
    if (setup->image_byte_order != XCB_IMAGE_ORDER_LSB_FIRST) return false;
    for (auto screen = xcb_setup_roots_iterator(setup); screen.rem; xcb_screen_next(&screen)) {
        for (auto depth = xcb_screen_allowed_depths_iterator(screen.data); depth.rem; xcb_depth_next(&depth)) {
            for (auto it = xcb_depth_visuals_iterator(depth.data); it.rem; xcb_visualtype_next(&it)) {
                if (it.data->visual_id == visual)
                    return it.data->red_mask == 0xff0000 && it.data->green_mask == 0xff00
                        && it.data->blue_mask == 0xff;
            }
        }
    }
    return false;
}

class X11WindowBackend final : public ICaptureBackend {
public:
    ~X11WindowBackend() override { Shutdown(); }
    bool Initialize(const CaptureConfig& cfg) override {
        connection_ = xcb_connect(nullptr, nullptr);
        if (xcb_connection_has_error(connection_)) return false;
        window_ = cfg.target_xid;
        const auto* composite = xcb_get_extension_data(connection_, &xcb_composite_id);
        const auto* res = xcb_get_extension_data(connection_, &xcb_res_id);
        if (!composite || !res || !composite->present || !res->present) return false;
        auto version = Reply(xcb_composite_query_version_reply(connection_,
            xcb_composite_query_version(connection_, 0, 4), nullptr));
        if (!version || (!version->major_version && version->minor_version < 2)
                || !OwnerMatches(connection_, window_)) return false;
        const uint32_t events = XCB_EVENT_MASK_STRUCTURE_NOTIFY;
        if (Reply(xcb_request_check(connection_, xcb_change_window_attributes_checked(
                connection_, window_, XCB_CW_EVENT_MASK, &events)))) return false;
        auto attributes = Reply(xcb_get_window_attributes_reply(connection_,
            xcb_get_window_attributes(connection_, window_), nullptr));
        if (!attributes || attributes->map_state != XCB_MAP_STATE_VIEWABLE
                || !HasBgrLayout(connection_, attributes->visual)) return false;
        if (Reply(xcb_request_check(connection_, xcb_composite_redirect_window_checked(
                connection_, window_, XCB_COMPOSITE_REDIRECT_AUTOMATIC)))) return false;
        pixmap_ = xcb_generate_id(connection_);
        if (Reply(xcb_request_check(connection_, xcb_composite_name_window_pixmap_checked(
                connection_, window_, pixmap_))) || !OwnerMatches(connection_, window_)) return false;
        auto geometry = Reply(xcb_get_geometry_reply(connection_, xcb_get_geometry(connection_, window_), nullptr));
        if (!geometry || !geometry->width || !geometry->height) return false;
        width_ = geometry->width;
        height_ = geometry->height;
        inset_ = geometry->border_width;
        interval_ = std::chrono::nanoseconds(1'000'000'000 / std::max(1u, cfg.fps));
        next_ = Clock::now();
        return true;
    }
    bool CaptureFrame(RawFrame& out) override {
        std::this_thread::sleep_until(next_);
        next_ = std::max(next_ + interval_, Clock::now());
        while (auto event = Reply(xcb_poll_for_event(connection_))) {
            const auto type = event->response_type & 0x7f;
            if (type == XCB_DESTROY_NOTIFY || type == XCB_UNMAP_NOTIFY) return false;
            if (type == XCB_CONFIGURE_NOTIFY) {
                const auto* size = reinterpret_cast<xcb_configure_notify_event_t*>(event.get());
                if (size->width != width_ || size->height != height_ || size->border_width != inset_) return false;
            }
        }
        frame_ = Reply(xcb_get_image_reply(connection_, xcb_get_image(connection_, XCB_IMAGE_FORMAT_Z_PIXMAP,
            pixmap_, inset_, inset_, width_, height_, UINT32_MAX), nullptr));
        if (!frame_ || static_cast<uint64_t>(xcb_get_image_data_length(frame_.get())) != uint64_t(width_) * height_ * 4)
            return false;
        out = {xcb_get_image_data(frame_.get()), uint32_t(width_) * 4, width_, height_, AV_PIX_FMT_BGR0,
               std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now().time_since_epoch()).count()};
        return true;
    }
    void Shutdown() override {
        frame_.reset();
        if (connection_) xcb_disconnect(connection_);
        connection_ = nullptr;
    }
    BackendType Type() const override { return BackendType::X11Grab; }
    uint32_t NativeWidth() const override { return width_; }
    uint32_t NativeHeight() const override { return height_; }
    std::string FailureReason() const override {
        return "The selected window must be a visible local X11 window with XComposite and X-Resource support. Select it again or use the desktop dialog.";
    }
private:
    xcb_connection_t* connection_ = nullptr;
    xcb_window_t window_ = 0;
    xcb_pixmap_t pixmap_ = 0;
    uint16_t width_ = 0, height_ = 0, inset_ = 0;
    std::unique_ptr<xcb_get_image_reply_t, decltype(&std::free)> frame_{nullptr, &std::free};
    Clock::time_point next_;
    std::chrono::nanoseconds interval_{};
};
} // namespace

std::unique_ptr<ICaptureBackend> MakeX11WindowBackend() { return std::make_unique<X11WindowBackend>(); }
} // namespace fthr
