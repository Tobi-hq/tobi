// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Fullscreen mouse handling: scrollbar hover/dragging, back-to-bottom click,
// collapsible card toggle, and viewport text selection with clipboard copy.

#include "fullscreen_app.hpp"

#include <algorithm>
#include <cmath>
#include <string>

namespace tobi::app {

bool FullscreenApp::is_on_scrollbar(int col, int row) const noexcept {
    return scrollbar_col_ > 0 && last_max_scroll_ > 0 &&
           col >= scrollbar_col_ - 1 && col <= scrollbar_col_ &&
           row >= viewport_row_start_ && row <= viewport_row_end_;
}

bool FullscreenApp::update_scrollbar_drag(int mouse_row) {
    if (last_max_scroll_ <= 0 || viewport_row_end_ < viewport_row_start_) return false;
    int viewport_h = std::max(1, viewport_row_end_ - viewport_row_start_ + 1);
    int track_travel = std::max(1, viewport_h - std::max(1, last_thumb_size_));
    int target_pos =
        std::clamp(mouse_row - viewport_row_start_ - scrollbar_drag_anchor_, 0, track_travel);
    double frac = static_cast<double>(target_pos) / static_cast<double>(track_travel);
    int next_scroll = std::clamp(static_cast<int>(std::lround((1.0 - frac) * last_max_scroll_)),
                                 0, last_max_scroll_);
    if (next_scroll == scroll_offset_) return false;
    scroll_offset_ = next_scroll;
    return true;
}

bool FullscreenApp::handle_viewport_mouse(const tobi::term::KeyEvent& kev) {
    auto map_to_doc = [&](int col, int row, int& out_line, int& out_col) {
        int max_line = std::max(0, static_cast<int>(last_plain_vlines_.size()) - 1);
        int rel_row = std::clamp(row, viewport_row_start_, viewport_row_end_) - viewport_row_start_;
        out_line = std::clamp(last_viewport_start_idx_ + rel_row, 0, max_line);
        out_col = std::clamp(col - 3, 0, last_inner_w_);
    };

    if (scrollbar_dragging_) {
        if (kev.kind == tobi::term::KeyKind::MouseDrag) {
            if (update_scrollbar_drag(kev.mouse_row)) {
                render();
            }
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::MouseLeftUp ||
            kev.kind == tobi::term::KeyKind::MouseMove) {
            scrollbar_dragging_ = false;
            scrollbar_hovered_ = is_on_scrollbar(kev.mouse_col, kev.mouse_row);
            render();
            return true;
        }
    }

    if (text_sel_.active) {
        if (kev.kind == tobi::term::KeyKind::MouseDrag) {
            if (kev.mouse_row < viewport_row_start_) {
                scroll_offset_ = std::min(last_max_scroll_, scroll_offset_ + 1);
            } else if (kev.mouse_row > viewport_row_end_) {
                scroll_offset_ = std::max(0, scroll_offset_ - 1);
            }
            int doc_line = 0, cell_col = 0;
            map_to_doc(kev.mouse_col, kev.mouse_row, doc_line, cell_col);
            text_sel_.extend(doc_line, cell_col);
            render();
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::MouseLeftUp ||
            kev.kind == tobi::term::KeyKind::MouseMove) {
            text_sel_.active = false;
            if (text_sel_.is_nonempty()) {
                std::string copied = text_sel_.extract_text(last_plain_vlines_);
                if (!copied.empty() && tobi::term::clipboard_copy(copied)) {
                    notify("Copied " + std::to_string(copied.size()) + " chars to clipboard",
                           2000);
                }
            } else {
                text_sel_.clear();
                if (kev.mouse_col >= 3 && kev.mouse_col < last_cols_) {
                    for (const auto& hit : collapsible_row_hits_) {
                        if (hit.first == kev.mouse_row) {
                            toggle_collapsible_at(hit.second);
                            break;
                        }
                    }
                }
            }
            render();
            return true;
        }
    }

    if (ops_panel_.is_open() || overlay_.is_open()) {
        return false;
    }

    if (kev.kind == tobi::term::KeyKind::MouseMove) {
        bool next_sb = is_on_scrollbar(kev.mouse_col, kev.mouse_row);
        bool next_btb = back_to_bottom_rect_.contains(kev.mouse_col, kev.mouse_row);
        if (next_sb != scrollbar_hovered_ || next_btb != back_to_bottom_hovered_) {
            scrollbar_hovered_ = next_sb;
            back_to_bottom_hovered_ = next_btb;
            render();
        }
        return true;
    }

    if (kev.kind == tobi::term::KeyKind::MouseLeftDown) {
        if (is_on_scrollbar(kev.mouse_col, kev.mouse_row)) {
            scrollbar_dragging_ = true;
            scrollbar_hovered_ = true;
            text_sel_.clear();
            if (kev.mouse_row >= last_thumb_row_start_ &&
                kev.mouse_row < last_thumb_row_start_ + last_thumb_size_) {
                scrollbar_drag_anchor_ = kev.mouse_row - last_thumb_row_start_;
            } else {
                scrollbar_drag_anchor_ = std::max(0, last_thumb_size_ / 2);
                update_scrollbar_drag(kev.mouse_row);
            }
            render();
            return true;
        }
        if (back_to_bottom_rect_.contains(kev.mouse_col, kev.mouse_row)) {
            scroll_offset_ = 0;
            back_to_bottom_hovered_ = false;
            text_sel_.clear();
            render();
            return true;
        }
        if (kev.mouse_row >= viewport_row_start_ && kev.mouse_row <= viewport_row_end_ &&
            kev.mouse_col >= 3 && kev.mouse_col < last_cols_ && !last_plain_vlines_.empty()) {
            int doc_line = 0, cell_col = 0;
            map_to_doc(kev.mouse_col, kev.mouse_row, doc_line, cell_col);
            text_sel_.begin(doc_line, cell_col);
            render();
            return true;
        }
        if (text_sel_.is_nonempty()) {
            text_sel_.clear();
            render();
        }
    }

    return false;
}

}  // namespace tobi::app
