#include "wddm_memory.h"

#include <cstdio>
#include <cstdlib>
#include <string_view>
#include <utility>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <dxgi1_4.h>
#endif

namespace engine::models::fish_drama3 {

struct WddmMemoryProbe::Impl {
#ifdef _WIN32
    HMODULE dxgi = nullptr;
    IDXGIAdapter3 * adapter = nullptr;
    LUID luid{};
    unsigned node = 0;

    ~Impl() {
        if (adapter) adapter->Release();
        if (dxgi) FreeLibrary(dxgi);
    }
#endif
};

WddmMemoryProbe::WddmMemoryProbe(std::unique_ptr<Impl> impl) : impl_(std::move(impl)) {}
WddmMemoryProbe::~WddmMemoryProbe() = default;

std::unique_ptr<WddmMemoryProbe> WddmMemoryProbe::create(ggml_backend_t backend) {
    const char * enabled = std::getenv("DRAMA3_SAID_WDDM_MEMORY");
    if (enabled == nullptr || std::string_view(enabled) != "1") return nullptr;
#ifdef _WIN32
    auto impl = std::make_unique<Impl>();
    static_assert(sizeof(impl->luid) == 8);
    const auto device = backend ? ggml_backend_get_device(backend) : nullptr;
    const auto registry = device ? ggml_backend_dev_backend_reg(device) : nullptr;
    using AdapterIdentity = bool (*)(ggml_backend_t, char *, unsigned *);
    const auto identity = registry ? reinterpret_cast<AdapterIdentity>(
        ggml_backend_reg_get_proc_address(registry, "ggml_backend_cuda_get_wddm_luid")) : nullptr;
    unsigned node_mask = 0;
    if (!identity || !identity(backend, reinterpret_cast<char *>(&impl->luid), &node_mask) ||
            (node_mask == 0 || (node_mask & (node_mask - 1)) != 0)) {
        std::fputs("[said-wddm] unavailable=unbound_cuda_adapter\n", stderr);
        return nullptr;
    }
    while (node_mask > 1) {
        node_mask >>= 1;
        ++impl->node;
    }
    impl->dxgi = LoadLibraryExW(L"dxgi.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    using CreateFactory = HRESULT (WINAPI *)(REFIID, void **);
    const auto create_factory = impl->dxgi
        ? reinterpret_cast<CreateFactory>(GetProcAddress(impl->dxgi, "CreateDXGIFactory1")) : nullptr;
    IDXGIFactory4 * factory = nullptr;
    if (!create_factory || FAILED(create_factory(IID_PPV_ARGS(&factory))) || !factory) {
        if (factory) factory->Release();
        std::fputs("[said-wddm] unavailable=dxgi_factory\n", stderr);
        return nullptr;
    }
    const HRESULT result = factory->EnumAdapterByLuid(impl->luid, IID_PPV_ARGS(&impl->adapter));
    factory->Release();
    if (FAILED(result) || !impl->adapter) {
        std::fputs("[said-wddm] unavailable=dxgi_adapter\n", stderr);
        return nullptr;
    }
    return std::unique_ptr<WddmMemoryProbe>(new WddmMemoryProbe(std::move(impl)));
#else
    (void)backend;
    std::fputs("[said-wddm] unavailable=non_windows\n", stderr);
    return nullptr;
#endif
}

void WddmMemoryProbe::sample(const char * phase) const noexcept {
#ifdef _WIN32
    DXGI_QUERY_VIDEO_MEMORY_INFO local{}, nonlocal{};
    const auto a = impl_->adapter->QueryVideoMemoryInfo(impl_->node, DXGI_MEMORY_SEGMENT_GROUP_LOCAL, &local);
    const auto b = impl_->adapter->QueryVideoMemoryInfo(impl_->node, DXGI_MEMORY_SEGMENT_GROUP_NON_LOCAL, &nonlocal);
    if (FAILED(a) || FAILED(b) || local.Budget == 0) {
        std::fprintf(stderr, "[said-wddm] phase=%s unavailable=query local_hr=%08lx nonlocal_hr=%08lx\n",
            phase, static_cast<unsigned long>(a), static_cast<unsigned long>(b));
        return;
    }
    std::fprintf(stderr,
        "[said-wddm] phase=%s adapter=%08lx%08lx node=%u local_used=%llu local_budget=%llu nonlocal_used=%llu nonlocal_budget=%llu\n",
        phase, static_cast<unsigned long>(impl_->luid.HighPart), static_cast<unsigned long>(impl_->luid.LowPart),
        impl_->node, static_cast<unsigned long long>(local.CurrentUsage), static_cast<unsigned long long>(local.Budget),
        static_cast<unsigned long long>(nonlocal.CurrentUsage), static_cast<unsigned long long>(nonlocal.Budget));
#else
    (void)phase;
#endif
}

} // namespace engine::models::fish_drama3
