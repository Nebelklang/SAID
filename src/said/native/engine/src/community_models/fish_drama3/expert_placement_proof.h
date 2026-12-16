#pragma once

#include <ggml-backend.h>
#include <stdexcept>
#include <string>
#include <unordered_set>

namespace said_balance {

// Opt-in audit of loaded Q4_K expert weights. This proves storage assignment,
// not GPU residency throughout inference or the dynamic execution order.
class PlacementProof {
    ggml_backend_buffer_type_t cuda_type_;
    std::unordered_set<const void *> seen_;
    std::string map_;

    void append(const ggml_tensor * t, bool down) {
        if (!t || !t->buffer || !t->data || t->view_src || !seen_.insert(t->data).second ||
            t->type != GGML_TYPE_Q4_K || t->ne[0] != (down ? 512 : 2048) ||
            t->ne[1] != (down ? 2048 : 512) || t->ne[2] != 256 || t->ne[3] != 1 ||
            !ggml_is_contiguous(t)) {
            throw std::runtime_error("Invalid or duplicate Q4_K expert tensor at slot " + std::to_string(map_.size()));
        }
        const bool host = ggml_backend_buffer_is_host(t->buffer);
        const bool cuda = ggml_backend_buffer_get_type(t->buffer) == cuda_type_;
        if (host == cuda) {
            throw std::runtime_error("Unknown expert buffer at slot " + std::to_string(map_.size()));
        }
        map_.push_back(host ? 'H' : 'C');
    }

public:
    explicit PlacementProof(ggml_backend_buffer_type_t cuda_type) : cuda_type_(cuda_type) {
        if (!cuda_type_) throw std::runtime_error("Missing CUDA buffer type");
    }

    void layer(const ggml_tensor * gate, const ggml_tensor * up, const ggml_tensor * down) {
        append(gate, false);
        append(up, false);
        append(down, true);
    }

    const std::string & layout() const { return map_; }
};

} // namespace said_balance
