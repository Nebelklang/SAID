#pragma once

#include <ggml-backend.h>

#include <memory>

namespace engine::models::fish_drama3 {

// Optional point samples for the process and node actually used by CUDA.
class WddmMemoryProbe {
public:
    static std::unique_ptr<WddmMemoryProbe> create(ggml_backend_t backend);
    ~WddmMemoryProbe();
    void sample(const char * phase) const noexcept;

private:
    struct Impl;
    explicit WddmMemoryProbe(std::unique_ptr<Impl> impl);
    std::unique_ptr<Impl> impl_;
};

} // namespace engine::models::fish_drama3
