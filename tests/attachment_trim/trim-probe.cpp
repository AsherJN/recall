#define NOMINMAX
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <d3d11.h>
#include <d3dcompiler.h>
#include <wrl/client.h>
#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

using Microsoft::WRL::ComPtr;

// This interface must match the method order in dxmt-v1-performance.patch.
struct Timing {
  UINT64 first, last, busy, active, cpuStart, cpuEnd;
  UINT buffers;
};
static_assert(sizeof(Timing) == 56);
struct Bench : IUnknown {
  virtual void STDMETHODCALLTYPE FrameBoundary() = 0;
  virtual UINT64 STDMETHODCALLTYPE CurrentFrame() = 0;
  virtual BOOL STDMETHODCALLTYPE QueryFrameTiming(UINT64, Timing *) = 0;
  virtual void STDMETHODCALLTYPE WaitIdle() = 0;
};
static constexpr GUID benchId = {0x1c7a9b37, 0x926d, 0x434a, {0x98, 0x42, 0xf6, 0xef, 0xb6, 0x29, 0xd0, 0x49}};

[[noreturn]] static void fail(const char *s, HRESULT hr = E_FAIL) {
  std::fprintf(stderr, "trim-probe: %s (%08lx)\n", s, (unsigned long)hr);
  std::exit(1);
}
#define CHECK(call)                                                                                                    \
  do {                                                                                                                 \
    HRESULT hr_ = (call);                                                                                              \
    if (FAILED(hr_)) fail(#call, hr_);                                                                                 \
  } while (0)

static ComPtr<ID3DBlob> compile(const std::string &src, const char *stage) {
  ComPtr<ID3DBlob> out, errors;
  HRESULT hr = D3DCompile(src.data(), src.size(), "trim.hlsl", nullptr, nullptr, "main", stage,
                          D3DCOMPILE_OPTIMIZATION_LEVEL3, 0, &out, &errors);
  if (FAILED(hr)) {
    std::fprintf(stderr, "%s\n%s\n", src.c_str(), errors ? (const char *)errors->GetBufferPointer() : "");
    fail(stage, hr);
  }
  return out;
}

constexpr DXGI_FORMAT formats[] = {
    DXGI_FORMAT_R8G8B8A8_UNORM_SRGB, DXGI_FORMAT_R16G16_FLOAT,    DXGI_FORMAT_R16G16B16A16_FLOAT,
    DXGI_FORMAT_R16G16B16A16_UINT,   DXGI_FORMAT_R11G11B10_FLOAT, DXGI_FORMAT_R16_FLOAT,
};
constexpr unsigned bpp[] = {4, 4, 8, 8, 4, 2};
constexpr unsigned four = 15, five = 31, six = 63, hole = 47, two = 3;
constexpr unsigned slots03 = 0x9, slots13 = 0xa;
constexpr unsigned alt = 64;
constexpr unsigned noise = 128;  // Noise limits compression during timing tests.
constexpr unsigned clear = 256;
constexpr unsigned depthPS = 257;
constexpr unsigned discardPS = 258;
constexpr unsigned reboundPS = 259;
constexpr unsigned atomicPS = 260;
enum class Partial { None, Red1, OddPixels };

// Powers of two avoid rounding differences during readback.
// The pixel pattern exposes incorrect row pitches and shifted views.
static std::string shader(unsigned mask, unsigned pattern = 0) {
  if (mask == atomicPS)
    return "RWBuffer<uint> counts : register(u2);"
           "float4 main(float4 p:SV_Position):SV_Target0 {"
           "InterlockedAdd(counts[0],1u); float t=(float)(((uint)p.x ^ (uint)p.y) & 1u);"
           "return float4(t,1.0-t,0.0,1.0); }";
  if (mask == reboundPS)
    return "float4 main(float4 p:SV_Position):SV_Target0 {"
           "float t=(float)(((uint)p.x ^ (uint)p.y) & 1u); return float4(0.5,1.0-t,t,1.0); }";
  if (mask == depthPS) return "float main():SV_Depth { return 0.25; }";
  if (mask == discardPS)
    return "float4 main(float4 p:SV_Position):SV_Target0 {"
           "if ((((uint)p.x ^ (uint)p.y) & 1u) == 0u) discard; return float4(1,1,1,1); }";
  const char *fields[] = {"float4 a:SV_Target0;", "float2 b:SV_Target1;", "float4 c:SV_Target2;",
                          "uint4 d:SV_Target3;",  "float3 e:SV_Target4;", "float f:SV_Target5;"};
  const char *outputs[] = {"o.a=float4(t,1.0-t,0.0,1.0);",  "o.b=float2(t,1.0-t);",     "o.c=float4(0.5,1.0-t,t,1.0);",
                           "o.d=uint4(x,y,x^y,123u+flag);", "o.e=float3(t,1.0-t,0.5);", "o.f=1.0-t;"};
  std::string s = "struct Output {";
  for (unsigned j = 0; j < 6; j++)
    if (mask & (1u << j)) s += fields[j];
  s += "}; Output main(float4 p:SV_Position){Output o;uint x=(uint)p.x;uint y=(uint)p.y;";
  s += (mask & alt) ? "uint flag=1u;" : "uint flag=0u;";
  if (pattern)
    s += "float t=(float)(((x >> " + std::to_string(pattern % 8) + "u) ^ (y >> " +
         std::to_string(pattern / 8) + "u) ^ flag) & 1u);";
  else
    s += "float t=(float)((x ^ y ^ flag) & 1u);";
  for (unsigned j = 0; j < 6; j++)
    if (mask & (1u << j)) s += outputs[j];
  if (mask & noise)
    s += "uint hash=x*73856093u+y*19349663u; hash=(hash^(hash>>16u))*2246822519u;"
         "hash=hash^(hash>>13u); o.e=float3(hash&255u,(hash>>8u)&255u,(hash>>16u)&255u)/255.0;"
         "o.f=(float)(hash>>24u)/255.0; o.a=float4(o.e,1.0); o.b=float2(o.f,o.e.x); o.c=float4(o.e,o.f);";
  return s + "return o;}";
}

static uint64_t pixel(unsigned rt, unsigned x, unsigned y, unsigned mask) {
  const unsigned flag = (mask & alt) ? 1 : 0;
  const bool t = (x ^ y ^ flag) & 1;
  constexpr uint64_t one = 0x3c00, half = 0x3800;
  switch (rt) {
  case 0:
    if (mask == clear) return 0xffff0000u;
    return t ? 0xff0000ffu : 0xff00ff00u;
  case 1:
    return t ? one : one << 16;
  case 2:
    return (one << 48) | (one << (t ? 32 : 16)) | half;
  case 3:
    return x | (uint64_t(y) << 16) | (uint64_t(x ^ y) << 32) | (uint64_t(123 + flag) << 48);
  case 4:
    return mask == clear ? (0x3c0u | (0x3c0u << 11) | (0x1e0u << 22)) : (0x1c0u << 22) | (0x3c0u << (t ? 0 : 11));
  case 5:
    return mask == clear ? half : (t ? 0 : one);
  default:
    fail("invalid target");
  }
}

struct Probe {
  unsigned w, h;
  ComPtr<ID3D11Device> device;
  ComPtr<ID3D11DeviceContext> ctx;
  ComPtr<Bench> bench;
  ComPtr<ID3D11Texture2D> color[6], depth, staging[6];
  ComPtr<ID3D11RenderTargetView> target[6];
  ID3D11RenderTargetView *views[6]{};
  ComPtr<ID3D11DepthStencilView> dsv;
  ComPtr<ID3D11VertexShader> vs;
  ComPtr<ID3D11PixelShader> ps[atomicPS + 1];
  ComPtr<ID3D11RasterizerState> rs;
  ComPtr<ID3D11DepthStencilState> ds;
  ComPtr<ID3D11BlendState> blend;
  unsigned verifications = 0;
  bool flushOnExit = true;

  Probe(unsigned width, unsigned height) : w(width), h(height) {
    D3D_FEATURE_LEVEL levels[] = {D3D_FEATURE_LEVEL_11_1, D3D_FEATURE_LEVEL_11_0}, level;
    CHECK(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, 0, levels, 2, D3D11_SDK_VERSION, &device,
                            &level, &ctx));
    device->QueryInterface(benchId, reinterpret_cast<void **>(bench.GetAddressOf()));
    D3D11_TEXTURE2D_DESC td{};
    td.Width = w;
    td.Height = h;
    td.MipLevels = 1;
    td.ArraySize = 1;
    td.SampleDesc.Count = 1;
    td.Usage = D3D11_USAGE_DEFAULT;
    td.BindFlags = D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE;
    for (unsigned i = 0; i < 6; i++) {
      td.Format = formats[i];
      CHECK(device->CreateTexture2D(&td, nullptr, &color[i]));
      CHECK(device->CreateRenderTargetView(color[i].Get(), nullptr, &target[i]));
      views[i] = target[i].Get();
    }
    td.Format = DXGI_FORMAT_D32_FLOAT_S8X24_UINT;
    td.BindFlags = D3D11_BIND_DEPTH_STENCIL;
    CHECK(device->CreateTexture2D(&td, nullptr, &depth));
    D3D11_DEPTH_STENCIL_VIEW_DESC vd{};
    vd.Format = td.Format;
    vd.ViewDimension = D3D11_DSV_DIMENSION_TEXTURE2D;
    CHECK(device->CreateDepthStencilView(depth.Get(), &vd, &dsv));
    auto code = compile("float4 main(uint id:SV_VertexID):SV_Position {float2 uv=float2((id<<1)&2,id&2);"
                        "return float4(uv*float2(2,-2)+float2(-1,1),0.5,1);}",
                        "vs_5_0");
    CHECK(device->CreateVertexShader(code->GetBufferPointer(), code->GetBufferSize(), nullptr, &vs));
    D3D11_RASTERIZER_DESC r{};
    r.FillMode = D3D11_FILL_SOLID;
    r.CullMode = D3D11_CULL_NONE;
    r.DepthClipEnable = TRUE;
    CHECK(device->CreateRasterizerState(&r, &rs));
    D3D11_DEPTH_STENCIL_DESC d{};
    d.DepthEnable = TRUE;
    d.DepthWriteMask = D3D11_DEPTH_WRITE_MASK_ALL;
    d.DepthFunc = D3D11_COMPARISON_ALWAYS;
    d.FrontFace =
        d.BackFace = {D3D11_STENCIL_OP_KEEP, D3D11_STENCIL_OP_KEEP, D3D11_STENCIL_OP_KEEP, D3D11_COMPARISON_ALWAYS};
    CHECK(device->CreateDepthStencilState(&d, &ds));
    D3D11_BLEND_DESC b{};
    for (auto &rt : b.RenderTarget) {
      rt.SrcBlend = rt.SrcBlendAlpha = D3D11_BLEND_ONE;
      rt.DestBlend = rt.DestBlendAlpha = D3D11_BLEND_ZERO;
      rt.BlendOp = rt.BlendOpAlpha = D3D11_BLEND_OP_ADD;
      rt.RenderTargetWriteMask = D3D11_COLOR_WRITE_ENABLE_ALL;
    }
    CHECK(device->CreateBlendState(&b, &blend));
    setupDrawState();
    ctx->ClearDepthStencilView(dsv.Get(), D3D11_CLEAR_DEPTH | D3D11_CLEAR_STENCIL, 1, 0);
    std::fprintf(stderr, "device feature_level=%x bench=%u size=%ux%u\n", level, bench ? 1 : 0, w, h);
  }
  void setupDrawState() {
    ctx->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    ctx->RSSetState(rs.Get());
    ctx->OMSetDepthStencilState(ds.Get(), 0);
    ctx->OMSetBlendState(blend.Get(), nullptr, ~0u);
    ctx->VSSetShader(vs.Get(), nullptr, 0);
  }
  ~Probe() {
    ctx->ClearState();
    if (flushOnExit) ctx->Flush();
  }
  void checkDefaultView() {
    D3D11_DEPTH_STENCIL_VIEW_DESC vd{};
    dsv->GetDesc(&vd);
    // A previous writable view can hide an uninitialized Flags field.
    vd.Flags = D3D11_DSV_READ_ONLY_DEPTH | D3D11_DSV_READ_ONLY_STENCIL;
    ComPtr<ID3D11DepthStencilView> readOnly;
    CHECK(device->CreateDepthStencilView(depth.Get(), &vd, &readOnly));
    CHECK(device->CreateDepthStencilView(depth.Get(), nullptr, dsv.ReleaseAndGetAddressOf()));
    dsv->GetDesc(&vd);
    if (vd.Flags) fail("unexpected flags on default depth-stencil view");
    verifyDepthStencil(false);
    CHECK(device->GetDeviceRemovedReason());
    std::printf("{\"mode\":\"default-dsv\",\"flags\":%u,\"ok\":true,\"checked_pixels\":%llu}\n",
                vd.Flags, 6ull * w * h * verifications);
  }
  void draw(unsigned mask, unsigned row = 0, unsigned rows = 0, float maxDepth = 1) {
    if (mask && !ps[mask]) {
      auto code = compile(shader(mask), "ps_5_0");
      CHECK(device->CreatePixelShader(code->GetBufferPointer(), code->GetBufferSize(), nullptr, &ps[mask]));
    }
    drawShader(ps[mask].Get(), row, rows, maxDepth);
  }
  void drawShader(ID3D11PixelShader *program, unsigned row, unsigned rows, float maxDepth) {
    D3D11_VIEWPORT vp = {0, float(row), float(w), float(rows ? rows : h), 0, maxDepth};
    ctx->RSSetViewports(1, &vp);
    ctx->PSSetShader(program, nullptr, 0);
    ctx->Draw(3, 0);
  }
  void start(unsigned count = 6, bool depthEnabled = true) {
    ctx->OMSetRenderTargets(count, count ? views : nullptr, depthEnabled ? dsv.Get() : nullptr);
  }
  void boundary() {
    if (bench)
      bench->FrameBoundary();
    else
      ctx->Flush();
  }
  void seed(unsigned mask) {
    start();
    draw(mask);
    boundary();
  }
  void verify(const char *name, unsigned before, unsigned first = 0, unsigned last = 0, unsigned clearMask = 0,
              Partial partial = Partial::None) {
    ctx->OMSetRenderTargets(0, nullptr, nullptr);
    for (unsigned i = 0; i < 6; i++) {
      if (!staging[i]) {
        D3D11_TEXTURE2D_DESC td{};
        color[i]->GetDesc(&td);
        td.Usage = D3D11_USAGE_STAGING;
        td.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
        td.BindFlags = 0;
        CHECK(device->CreateTexture2D(&td, nullptr, &staging[i]));
      }
      ctx->CopyResource(staging[i].Get(), color[i].Get());
    }
    for (unsigned i = 0; i < 6; i++) {
      unsigned bit = 1u << i;
      unsigned initial = clearMask & bit ? clear : before;
      unsigned which = last & bit ? last : first & bit ? first : initial;
      D3D11_MAPPED_SUBRESOURCE map{};
      CHECK(ctx->Map(staging[i].Get(), 0, D3D11_MAP_READ, 0, &map));
      if (map.RowPitch < w * bpp[i]) fail("short readback row");
      for (unsigned y = 0; y < h; y++) {
        auto row = static_cast<const uint8_t *>(map.pData) + size_t(y) * map.RowPitch;
        for (unsigned x = 0; x < w; x++) {
          bool discarded = partial == Partial::OddPixels && !((x ^ y) & 1);
          uint64_t got = 0, want = pixel(i, x, y, discarded ? initial : which);
          if (partial == Partial::Red1 && i == 1) want = (want & 0xffff) | (pixel(i, x, y, initial) & 0xffff0000);
          std::memcpy(&got, row + x * bpp[i], bpp[i]);
          if (got != want) {
            std::fprintf(stderr, "%s: slot %u pixel (%u,%u) expected %llx got %llx\n", name, i, x, y,
                         (unsigned long long)want, (unsigned long long)got);
            std::exit(2);
          }
        }
      }
      ctx->Unmap(staging[i].Get(), 0);
    }
    ++verifications;
  }
  void clearTails(unsigned mask = 48) {
    const float e[] = {1, 1, 1, 1}, f[] = {0.5f, 0, 0, 0};
    if (mask & 16) ctx->ClearRenderTargetView(views[4], e);
    if (mask & 32) ctx->ClearRenderTargetView(views[5], f);
  }
  ComPtr<ID3D11BlendState> maskedBlend(unsigned live, bool redOnly1 = false) {
    D3D11_BLEND_DESC b{};
    blend->GetDesc(&b);
    b.IndependentBlendEnable = TRUE;
    auto base = b.RenderTarget[0];
    for (unsigned i = 0; i < 8; ++i) {
      b.RenderTarget[i] = base;
      if (!(live & (1u << i))) b.RenderTarget[i].RenderTargetWriteMask = 0;
    }
    if (redOnly1) b.RenderTarget[1].RenderTargetWriteMask = D3D11_COLOR_WRITE_ENABLE_RED;
    ComPtr<ID3D11BlendState> result;
    CHECK(device->CreateBlendState(&b, &result));
    return result;
  }
  void startSparse() {
    ID3D11RenderTargetView *sparse[] = {views[0], nullptr, nullptr, views[3]};
    ctx->OMSetRenderTargets(4, sparse, dsv.Get());
  }
  void verifyMasked(unsigned a, unsigned b, bool warm) {
    auto m03 = maskedBlend(slots03), m13 = maskedBlend(slots13), red = maskedBlend(0, true);
    if (warm) {
      ctx->OMSetBlendState(m03.Get(), nullptr, ~0u);
      for (unsigned i = 0; i < 12; ++i) {
        start();
        draw(six | ((i & 1) ? alt : 0));
        boundary();
      }
    }
    for (unsigned n : {six, four}) {
      ctx->OMSetBlendState(blend.Get(), nullptr, ~0u);
      seed(six | a);
      start();
      ctx->OMSetBlendState(m03.Get(), nullptr, ~0u);
      draw(n | b);
      boundary();
      verify("independent write masks", six | a, slots03 | b);
    }
    ctx->OMSetBlendState(blend.Get(), nullptr, ~0u);
    seed(six | a);
    start();
    ctx->OMSetBlendState(m03.Get(), nullptr, ~0u);
    draw(six | b);
    ctx->OMSetBlendState(red.Get(), nullptr, ~0u);
    draw(six | b);
    boundary();
    verify("late red-only slot 1", six | a, slots03 | b, 2 | b, 0, Partial::Red1);

    // Opposite patterns make a missing write visible.
    ctx->OMSetBlendState(blend.Get(), nullptr, ~0u);
    seed(six | a);
    start(2);
    draw(2 | b);
    boundary();
    verify("slot 1 seed", six | a, 2 | b);
    start();
    ctx->OMSetBlendState(m03.Get(), nullptr, ~0u);
    draw(six | b);
    ctx->OMSetBlendState(m13.Get(), nullptr, ~0u);
    draw(four | a);
    boundary();
    verify("changing write masks", six | a, slots03 | b, slots13 | a);
    ctx->OMSetBlendState(blend.Get(), nullptr, ~0u);
    seed(six | a);
    startSparse();
    draw(slots03 | b);
    boundary();
    verify("manual sparse", six | a, slots03 | b);
  }
  void expectSamples(ID3D11Query *q, UINT64 expected) {
    UINT64 got = ~UINT64(0);
    HRESULT hr = ctx->GetData(q, &got, sizeof(got), 0);
    if (hr != S_OK || got != expected) {
      std::fprintf(stderr, "expected %llu visible samples, got %llu\n", expected, got);
      fail("occlusion query", hr);
    }
  }
  void verifyDiscard(ID3D11DepthStencilState *write, ID3D11DepthStencilState *read, ID3D11Query *q, bool warm) {
    auto none = maskedBlend(0);
    ctx->OMSetDepthStencilState(write, 117);
    ctx->OMSetBlendState(none.Get(), nullptr, ~0u);
    if (warm) {
      for (unsigned i = 0; i < 12; ++i) {
        start(1);
        draw(discardPS);
        boundary();
      }
    }
    // A pipeline from the first pass must never suppress the clear in the second pass.
    for (unsigned clearColor : {0u, 1u}) {
      ctx->OMSetDepthStencilState(ds.Get(), 0);
      ctx->OMSetBlendState(blend.Get(), nullptr, ~0u);
      seed(six);
      ctx->ClearDepthStencilView(dsv.Get(), D3D11_CLEAR_DEPTH | D3D11_CLEAR_STENCIL, 0.25f, 0);
      start(1);
      const float blue[] = {0, 0, 1, 1};
      if (clearColor) ctx->ClearRenderTargetView(views[0], blue);
      ctx->OMSetDepthStencilState(write, 117);
      ctx->OMSetBlendState(none.Get(), nullptr, ~0u);
      ctx->Begin(q);
      draw(discardPS);
      ctx->End(q);
      boundary();
      verify("masked discard", six, 0, 0, clearColor);
      expectSamples(q, UINT64(w) * h / 2);

      // The discard leaves even pixels at depth 0.25 with stencil 0.
      ctx->OMSetBlendState(blend.Get(), nullptr, ~0u);
      ctx->OMSetDepthStencilState(read, 117);
      start();
      draw(six | alt);
      boundary();
      verify("discard survivors", six, six | alt, 0, clearColor, Partial::OddPixels);
      ctx->OMSetDepthStencilState(read, 0);
      start();
      draw(six | alt, 0, 0, 0.5f);
      boundary();
      verify("discarded depth and stencil", six, six | alt);
    }
  }
  void verifyDepthStencil(bool warm) {
    // Only the test pass writes depth 0.5 and stencil 117. The later draw needs both values.
    D3D11_DEPTH_STENCIL_DESC desc{};
    ds->GetDesc(&desc);
    desc.StencilEnable = TRUE;
    desc.StencilReadMask = desc.StencilWriteMask = 255;
    desc.FrontFace.StencilPassOp = desc.BackFace.StencilPassOp = D3D11_STENCIL_OP_REPLACE;
    ComPtr<ID3D11DepthStencilState> write, read;
    CHECK(device->CreateDepthStencilState(&desc, &write));
    desc.DepthFunc = desc.FrontFace.StencilFunc = desc.BackFace.StencilFunc = D3D11_COMPARISON_EQUAL;
    desc.DepthWriteMask = D3D11_DEPTH_WRITE_MASK_ZERO;
    desc.StencilWriteMask = 0;
    desc.FrontFace.StencilPassOp = desc.BackFace.StencilPassOp = D3D11_STENCIL_OP_KEEP;
    CHECK(device->CreateDepthStencilState(&desc, &read));
    seed(six);
    ctx->ClearDepthStencilView(dsv.Get(), D3D11_CLEAR_DEPTH | D3D11_CLEAR_STENCIL, 1, 0);
    D3D11_QUERY_DESC qd = {D3D11_QUERY_OCCLUSION, 0};
    ComPtr<ID3D11Query> q;
    CHECK(device->CreateQuery(&qd, &q));
    ctx->OMSetDepthStencilState(read.Get(), 0);
    start();
    ctx->Begin(q.Get());
    draw(four | alt);
    ctx->End(q.Get());
    boundary();
    verify("depth reject", six);
    expectSamples(q.Get(), 0);
    ctx->OMSetDepthStencilState(write.Get(), 117);
    start();
    draw(four | alt);
    boundary();
    ctx->OMSetDepthStencilState(read.Get(), 117);
    start();
    draw(six | alt);
    boundary();
    verify("depth and stencil", six, six | alt);
    D3D11_DEPTH_STENCIL_VIEW_DESC vd{};
    dsv->GetDesc(&vd);
    vd.Flags = D3D11_DSV_READ_ONLY_DEPTH | D3D11_DSV_READ_ONLY_STENCIL;
    ComPtr<ID3D11DepthStencilView> readOnly;
    CHECK(device->CreateDepthStencilView(depth.Get(), &vd, &readOnly));
    for (unsigned count : {2u, 1u}) {
      for (unsigned mask : {0u, depthPS}) {
        const float maxDepth = mask == depthPS ? 0.5f : 1.0f;
        ctx->OMSetDepthStencilState(write.Get(), 117);
        if (warm) {
          for (unsigned i = 0; i < 12; i++) {
            start(count);
            draw(mask);
            boundary();
          }
        }
        for (bool queried : {false, true}) {
          ctx->OMSetDepthStencilState(ds.Get(), 0);
          seed(six);
          ctx->ClearDepthStencilView(dsv.Get(), D3D11_CLEAR_DEPTH | D3D11_CLEAR_STENCIL, 1, 0);
          ctx->OMSetDepthStencilState(write.Get(), 117);
          start(count);
          if (queried) ctx->Begin(q.Get());
          draw(mask);
          if (queried) ctx->End(q.Get());
          boundary();
          verify(mask ? "SV_Depth colors" : "null PS colors", six);
          if (queried) expectSamples(q.Get(), UINT64(w) * h);

          // The depth test succeeds on both draws. Only the second stencil reference should match.
          unsigned low = ((1u << count) - 1) | alt;
          ctx->OMSetRenderTargets(count, views, readOnly.Get());
          ctx->OMSetDepthStencilState(read.Get(), 118);
          ctx->Begin(q.Get());
          draw(mask);
          ctx->End(q.Get());
          ctx->OMSetDepthStencilState(read.Get(), 117);
          draw(low, 0, 0, maxDepth);
          boundary();
          verify("mixed read-only", six, low);
          expectSamples(q.Get(), 0);
          start();
          draw(six | alt, 0, 0, maxDepth);
          boundary();
          verify("later depth and stencil read", six, six | alt);
        }
      }
    }
    verifyDiscard(write.Get(), read.Get(), q.Get(), warm);
    ctx->OMSetDepthStencilState(ds.Get(), 0);
  }
  // A separate process makes any trim event a failure, even during warmup.
  void verifyGuards() {
    seed(six | alt);
    for (unsigned kind = 0; kind < 3; ++kind) {
      D3D11_TEXTURE2D_DESC td{};
      color[0]->GetDesc(&td);
      D3D11_RENDER_TARGET_VIEW_DESC vd{};
      vd.Format = td.Format;
      if (kind == 0) {
        td.SampleDesc.Count = 4;
        vd.ViewDimension = D3D11_RTV_DIMENSION_TEXTURE2DMS;
      } else if (kind == 1) {
        td.ArraySize = 2;
        vd.ViewDimension = D3D11_RTV_DIMENSION_TEXTURE2DARRAY;
        vd.Texture2DArray.ArraySize = 1;
        vd.Texture2DArray.FirstArraySlice = 1;
      } else {
        td.MipLevels = 2;
        vd.ViewDimension = D3D11_RTV_DIMENSION_TEXTURE2D;
      }
      ComPtr<ID3D11Texture2D> t[2];
      ComPtr<ID3D11RenderTargetView> rtv[2];
      const float blue[] = {0, 0, 1, 1};
      for (unsigned i = 0; i < 2; ++i) {
        CHECK(device->CreateTexture2D(&td, nullptr, &t[i]));
        CHECK(device->CreateRenderTargetView(t[i].Get(), &vd, &rtv[i]));
        ctx->ClearRenderTargetView(rtv[i].Get(), blue);
      }
      boundary();
      ID3D11RenderTargetView *pair[] = {rtv[0].Get(), rtv[1].Get()};
      for (unsigned i = 0; i < 32; ++i) {
        ctx->OMSetRenderTargets(2, pair, nullptr);
        draw(1);
        boundary();
      }
      ctx->OMSetRenderTargets(0, nullptr, nullptr);
      for (unsigned i = 0; i < 2; ++i) {
        if (td.SampleDesc.Count > 1)
          ctx->ResolveSubresource(color[0].Get(), 0, t[i].Get(), 0, td.Format);
        else
          ctx->CopySubresourceRegion(color[0].Get(), 0, 0, 0, 0, t[i].Get(), kind == 1 ? 1 : 0, nullptr);
        verify(i ? "guard untouched" : "guard written", six | alt, i ? 0 : 1, 0, i ? 1 : 0);
      }
    }

    D3D11_BUFFER_DESC bd{};
    bd.ByteWidth = sizeof(UINT);
    bd.BindFlags = D3D11_BIND_UNORDERED_ACCESS;
    UINT zero = 0;
    D3D11_SUBRESOURCE_DATA initial{&zero, 0, 0};
    ComPtr<ID3D11Buffer> counter, readback;
    CHECK(device->CreateBuffer(&bd, &initial, &counter));
    D3D11_UNORDERED_ACCESS_VIEW_DESC ud{};
    ud.Format = DXGI_FORMAT_R32_UINT;
    ud.ViewDimension = D3D11_UAV_DIMENSION_BUFFER;
    ud.Buffer.NumElements = 1;
    ComPtr<ID3D11UnorderedAccessView> uav;
    CHECK(device->CreateUnorderedAccessView(counter.Get(), &ud, &uav));
    ID3D11UnorderedAccessView *slot = uav.Get();
    for (unsigned i = 0; i < 32; ++i) {
      ctx->OMSetRenderTargetsAndUnorderedAccessViews(2, views, nullptr, 2, 1, &slot, nullptr);
      draw(atomicPS);
      boundary();
    }
    slot = nullptr;
    ctx->OMSetRenderTargetsAndUnorderedAccessViews(0, nullptr, nullptr, 2, 1, &slot, nullptr);
    verify("UAV color", six | alt, 1);
    bd.BindFlags = 0;
    bd.Usage = D3D11_USAGE_STAGING;
    bd.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    CHECK(device->CreateBuffer(&bd, nullptr, &readback));
    ctx->CopyResource(readback.Get(), counter.Get());
    D3D11_MAPPED_SUBRESOURCE map{};
    CHECK(ctx->Map(readback.Get(), 0, D3D11_MAP_READ, 0, &map));
    UINT count;
    std::memcpy(&count, map.pData, sizeof(count));
    ctx->Unmap(readback.Get(), 0);
    if (count != 32 * w * h) fail("wrong UAV fragment count");
    CHECK(device->GetDeviceRemovedReason());
    std::printf("{\"mode\":\"guards\",\"checked_pixels\":%llu,\"fragments\":%u,\"ok\":true}\n",
                (unsigned long long)verifications * w * h * 6, count);
  }
  void verifyDeferred() {
    auto immediate = ctx;
    ComPtr<ID3D11DeviceContext> deferred;
    CHECK(device->CreateDeferredContext(0, &deferred));
    auto record = [&](unsigned draws, bool full) {
      ctx = deferred;
      setupDrawState();
      start();
      for (unsigned i = 0; i < draws; ++i)
        draw(four | (i % 2 ? alt : 0));
      if (full) draw(six | alt);
      ComPtr<ID3D11CommandList> list;
      CHECK(ctx->FinishCommandList(FALSE, &list));
      ctx = immediate;
      return list;
    };
    auto partial = record(64, false), full = record(64, true);
    for (unsigned i = 0; i < 24; ++i) {
      seed(six);
      ctx->ExecuteCommandList(partial.Get(), TRUE);
      if (i % 2)
        ctx->ExecuteCommandList(full.Get(), TRUE);
      boundary();
      verify("reused deferred list", six, (i % 2 ? six : four) | alt);
    }
    // This list crosses the boundary between command arena chunks.
    auto large = record(16384, false);
    for (unsigned i = 0; i < 2; ++i) {
      seed(six);
      ctx->ExecuteCommandList(large.Get(), TRUE);
      boundary();
      verify("multi-chunk deferred list", six, four | alt);
    }
    CHECK(device->GetDeviceRemovedReason());
    std::printf("{\"mode\":\"deferred\",\"checked_pixels\":%llu,\"ok\":true}\n", 6ull * w * h * verifications);
  }
  void verifyLayouts(bool wideFirst) {
    for (unsigned i = 0; i < 128; ++i) {
      bool wide = i < 48 ? wideFirst : bool(i & 1);
      std::fprintf(stderr, "BEGIN LAYOUT %u\n", i);
      seed(six);
      start(5);
      for (unsigned j = 0; j < 41; ++j) {
        draw(1);
        draw(1 | alt);
      }
      if (wide)
        draw((1u << 3) | alt);
      boundary();
      verify("changing layout", six, (wide ? 9 : 1) | alt);
      if (i < 64)
        Sleep(2);  // Both asynchronous requests need time to start.
    }
    CHECK(device->GetDeviceRemovedReason());
    std::printf("{\"mode\":\"layouts\",\"checked_pixels\":%llu,\"ok\":true}\n", 6ull * w * h * verifications);
  }
  void verifyIndirect(bool paced) {
    // A final write to all slots must invalidate a previously safe layout.
    const UINT commands[] = {0, 3, 1, 0, 0, 3, 1, 0, 0, 0, 3, 0, 0, 0, 0};
    const UINT indices[] = {0, 1, 2};
    auto buffer = [&](const UINT *data, UINT size, UINT bind, UINT misc) {
      D3D11_BUFFER_DESC desc{};
      desc.ByteWidth = size;
      desc.BindFlags = bind;
      desc.MiscFlags = misc;
      D3D11_SUBRESOURCE_DATA init{data, 0, 0};
      ComPtr<ID3D11Buffer> result;
      CHECK(device->CreateBuffer(&desc, &init, &result));
      return result;
    };
    auto args = buffer(commands, sizeof(commands), 0, D3D11_RESOURCE_MISC_DRAWINDIRECT_ARGS);
    auto index = buffer(indices, sizeof(indices), D3D11_BIND_INDEX_BUFFER, 0);
    ctx->IASetIndexBuffer(index.Get(), DXGI_FORMAT_R32_UINT, 0);
    seed(six | alt);
    for (bool indexed : {false, true}) {
      unsigned live = indexed ? 1u << 5 : slots13;
      auto masked = maskedBlend(live);
      auto indirect = [&](bool empty) {
        if (indexed)
          ctx->DrawIndexedInstancedIndirect(args.Get(), empty ? 40 : 20);
        else
          ctx->DrawInstancedIndirect(args.Get(), empty ? 40 : 4);
      };
      for (unsigned pass = 0; pass < 24; ++pass) {
        ctx->OMSetBlendState(blend.Get(), nullptr, ~0u);
        seed(six);
        start(6, indexed);
        ctx->OMSetBlendState(masked.Get(), nullptr, ~0u);
        ctx->PSSetShader(ps[six | alt].Get(), nullptr, 0);
        indirect(false);
        ctx->PSSetShader(ps[six].Get(), nullptr, 0);
        indirect(true);
        const bool full = (pass % 3) == 2;
        if (full) {
          ctx->OMSetBlendState(blend.Get(), nullptr, ~0u);
          ctx->PSSetShader(ps[six | alt].Get(), nullptr, 0);
          indirect(false);
        }
        boundary();
        verify("indirect", six, (full ? six : live) | alt);
        // The retry gives a pending pipeline time to compile on a busy machine.
        if (paced && pass + 1 < 24)
          Sleep(20);
      }
    }
    CHECK(device->GetDeviceRemovedReason());
    std::printf("{\"mode\":\"indirect\",\"checked_pixels\":%llu,\"ok\":true}\n", 6ull * w * h * verifications);
  }
  void verifySuite(unsigned repetitions) {
    ComPtr<ID3D11ShaderResourceView> input;
    CHECK(device->CreateShaderResourceView(color[5].Get(), nullptr, &input));
    auto code = compile("Texture2D<float> src : register(t0);"
                        "float4 main(float4 p:SV_Position):SV_Target0 {"
                        "float f=src.Load(int3(p.xy,0)); return float4(1-f,f,0,1); }", "ps_5_0");
    ComPtr<ID3D11PixelShader> sample;
    CHECK(device->CreatePixelShader(code->GetBufferPointer(), code->GetBufferSize(), nullptr, &sample));
    for (unsigned i = 0; i < 24; i++) {
      unsigned s = six | ((i & 1) ? alt : 0), n = four | ((i & 1) ? 0 : alt);
      seed(s);
      if (i < 2) verify("seed", s);
      start();
      draw(n);
      boundary();
      verify("warm", s, n);
    }
    for (unsigned i = 0; i < repetitions; i++) {
      unsigned a = (i & 1) ? alt : 0, b = a ^ alt;
      // A CPU readback between passes would hide a missing GPU dependency on slot 5.
      seed(six | a);
      start();
      draw(four | b);
      start(1);
      ctx->PSSetShaderResources(0, 1, input.GetAddressOf());
      drawShader(sample.Get(), 0, 0, 1);
      ID3D11ShaderResourceView *none = nullptr;
      ctx->PSSetShaderResources(0, 1, &none);
      boundary();
      verify("read omitted target", six | a, four | b, 1 | a);
      for (unsigned n : {five, two, hole, six}) {
        seed(six | a);
        start();
        draw(n | b);
        boundary();
        verify("single", six | a, n | b);
      }
      for (unsigned n : {six, four, two, hole}) {
        seed(six | a);
        start();
        draw(n | b);
        draw(four | a);
        boundary();
        verify("first writes", six | a, n | b, four | a);
        seed(six | a);
        start();
        draw(four | b);
        draw(n | a);
        boundary();
        verify("last writes", six | a, four | b, n | a);
      }
      seed(six | a);
      start();
      draw(four | a);
      draw(six | b);
      boundary();
      verify("last changes high slots", six | a, four | a, six | b);
      seed(six | a);
      start();
      for (unsigned j = 0; j < 32; ++j) {
        draw(four | a);
        draw(four | b);
      }
      boundary();
      verify("repeated pipelines", six | a, four | b);
      // A pipeline for the previous slot format would interpret the same bytes differently.
      start();
      draw(six | alt);
      std::swap(views[0], views[2]);
      start();
      draw(reboundPS);
      std::swap(views[0], views[2]);
      start();
      draw(1);
      boundary();
      verify("rebound formats", six | alt, 4, 1);
      // Without a flush, DXMT can merge these passes.
      for (unsigned n : {four, six}) {
        seed(six | a);
        start();
        draw(n | b);
        ctx->OMSetRenderTargets(0, nullptr, nullptr);
        start();
        draw(four | a);
        boundary();
        verify("rebound", six | a, n | b, four | a);
      }
      for (unsigned tails : {16u, 32u, 48u}) {
        seed(six | a);
        start();
        clearTails(tails);
        draw(four | b);
        boundary();
        verify("cleared tails", six | a, four | b, 0, tails);
      }
      seed(six | a);
      start(6, false);
      draw(four | b);
      boundary();
      verify("no depth", six | a, four | b);
      seed(six | a);
      views[4] = nullptr;
      start();
      draw(hole | b);
      boundary();
      views[4] = target[4].Get();
      verify("unbound slot 4", six | a, hole | b);
      seed(six | a);
      start(4);
      draw(four | b);
      boundary();
      verify("manual four", six | a, four | b);
      D3D11_QUERY_DESC qd = {D3D11_QUERY_OCCLUSION, 0};
      ComPtr<ID3D11Query> q;
      CHECK(device->CreateQuery(&qd, &q));
      seed(six | a);
      start();
      ctx->Begin(q.Get());
      draw(four | b);
      ctx->End(q.Get());
      boundary();
      verify("occlusion", six | a, four | b);
      expectSamples(q.Get(), UINT64(w) * h);
      verifyDepthStencil(i == 0);
      verifyMasked(a, b, i == 0);
    }
    CHECK(device->GetDeviceRemovedReason());
    std::printf("{\"mode\":\"verify\",\"passes\":%u,\"checked_pixels\":%llu,\"ok\":true}\n", verifications,
                (unsigned long long)verifications * w * h * 6);
  }

  void time(const std::string &mode, unsigned frames, unsigned warmup, unsigned draws, const std::string &fill,
            unsigned passes, unsigned pipelines) {
    if (!bench) fail("DXMT benchmark interface unavailable");
    if (pipelines < 2) fail("pipeline cycle must be at least two");
    const bool pixelDepth = mode == "depth-ps" || mode == "depth-ps-manual";
    const bool depthOnly = pixelDepth || mode == "depth" || mode == "depth-manual";
    const bool masked = mode == "masked", sparse = mode == "masked-manual";
    if (!depthOnly && !masked && !sparse && mode != "trim" && mode != "manual" && mode != "full" && mode != "mixed" &&
        mode != "no-depth" && mode != "clear")
      fail("unknown timing mode");
    if (fill != "checker" && fill != "noise" && fill != "clear") fail("fill must be checker/noise/clear");
    // Alternating depth views prevent a merge. Shared color writes prevent reordering.
    ComPtr<ID3D11DepthStencilView> other;
    if (passes > 1) {
      if (depthOnly || mode == "no-depth") fail("multiple passes need writable colors and depth");
      D3D11_TEXTURE2D_DESC td{};
      D3D11_DEPTH_STENCIL_VIEW_DESC vd{};
      depth->GetDesc(&td);
      dsv->GetDesc(&vd);
      ComPtr<ID3D11Texture2D> texture;
      CHECK(device->CreateTexture2D(&td, nullptr, &texture));
      CHECK(device->CreateDepthStencilView(texture.Get(), &vd, &other));
      ctx->ClearDepthStencilView(other.Get(), D3D11_CLEAR_DEPTH | D3D11_CLEAR_STENCIL, 1, 0);
    }
    seed(six | alt | (fill == "noise" ? noise : 0));
    if (fill == "clear") {
      clearTails();
      if (depthOnly || masked || sparse) {
        const float black[4]{};
        for (unsigned i = 0; i < 3; ++i) ctx->ClearRenderTargetView(views[i], black);
      }
      boundary();
    }
    const bool manualDepth = mode == "depth-manual" || mode == "depth-ps-manual";
    const unsigned targets = manualDepth ? 0 : depthOnly ? 2 : mode == "manual" ? 4 : 6;
    const bool depthEnabled = mode != "no-depth", doClear = mode == "clear";
    const bool full = mode == "full" || masked, mixed = mode == "mixed";
    if (masked) ctx->OMSetBlendState(maskedBlend(slots03).Get(), nullptr, ~0u);
    std::vector<ComPtr<ID3D11PixelShader>> programs;
    if (pipelines > 2) {
      if (depthOnly || draws < pipelines + unsigned(mixed)) fail("need a full cycle of color draws");
      const unsigned outputs = sparse ? slots03 : full ? six : four;
      programs.resize(pipelines);
      for (unsigned i = 0; i < pipelines; ++i) {
        auto code = compile(shader(outputs | ((i & 1) ? alt : 0), i / 2), "ps_5_0");
        CHECK(device->CreatePixelShader(code->GetBufferPointer(), code->GetBufferSize(), nullptr, &programs[i]));
      }
    }
    auto pass = [&] {
      if (sparse)
        startSparse();
      else
        start(targets, depthEnabled);
      if (doClear) clearTails();
      for (unsigned i = 0; i < draws; i++) {
        unsigned n = sparse ? slots03 : full || (mixed && i == draws - 1) ? six : four;
        unsigned y = h * i / draws;
        unsigned rows = h * (i + 1) / draws - y;
        if (!programs.empty() && !(mixed && i == draws - 1))
          drawShader(programs[i % pipelines].Get(), y, rows, 1);
        else
          draw(depthOnly ? (pixelDepth ? depthPS : 0) : n | ((i & 1) ? alt : 0), y, rows);
      }
    };
    auto frame = [&] {
      for (unsigned j = 0; j < passes; ++j) {
        pass();
        if (other) dsv.Swap(other);
      }
      boundary();
    };
    for (unsigned i = 0; i < warmup; i++) frame();
    bench->WaitIdle();
    LARGE_INTEGER frequency, first, last;
    QueryPerformanceFrequency(&frequency);
    std::vector<UINT64> ids(frames);
    QueryPerformanceCounter(&first);
    for (auto &id : ids) {
      id = bench->CurrentFrame();
      frame();
    }
    bench->WaitIdle();
    QueryPerformanceCounter(&last);
    CHECK(device->GetDeviceRemovedReason());
    std::vector<double> active, busy, cpu;
    unsigned long long bufs = 0;
    UINT64 firstEnd = 0, lastEnd = 0;
    for (auto id : ids) {
      Timing t{};
      if (!bench->QueryFrameTiming(id, &t) || !t.buffers || !t.busy) fail("missing GPU timings; set DXMT_BENCH=1");
      active.push_back(t.active / 1000.0);
      busy.push_back(t.busy / 1000.0);
      if (t.cpuStart && t.cpuEnd >= t.cpuStart) cpu.push_back((t.cpuEnd - t.cpuStart) / 1000.0);
      bufs += t.buffers;
      if (!firstEnd) firstEnd = t.last;
      lastEnd = std::max(lastEnd, t.last);
    }
    auto pct = [](std::vector<double> v, double p) {
      if (v.empty()) return -1.0;
      std::sort(v.begin(), v.end());
      return v[size_t(p * (v.size() - 1))];
    };
    double wall = (last.QuadPart - first.QuadPart) * 1e6 / frequency.QuadPart / frames;
    // The first frame can include work from the warmup fence.
    double interval = frames > 1 ? (lastEnd - firstEnd) / 1000.0 / (frames - 1) : -1.0;
    std::printf("{\"mode\":\"%s\",\"width\":%u,\"height\":%u,\"frames\":%u,\"warmup\":%u,\"draws\":%u,\"passes\":%u,"
                "\"pipeline_cycle\":%u,\"buffers\":%llu,\"wall_mean_us\":%.3f,\"active_p50_us\":%.3f,\"active_p95_us\":%.3f,"
                "\"busy_p50_us\":%.3f,\"busy_p95_us\":%.3f,\"cpu_p50_us\":%.3f,\"fill\":\"%s\",\"gpu_mean_us\":%.3f}\n",
                mode.c_str(), w, h, frames, warmup, draws, passes, depthOnly ? 1 : std::min(draws - unsigned(mixed), pipelines),
                bufs, wall, pct(active, .5), pct(active, .95),
                pct(busy, .5), pct(busy, .95), pct(cpu, .5), fill.c_str(), interval);
  }
};

namespace {
static BYTE writes(unsigned mask, unsigned i) {
  return mask & (1u << i) ? 1 + (i * 11 + mask * 7) % 15 : 0;
}
static bool additive(unsigned mask, unsigned i) {
  return ((i + mask) & 1) != 0;
}
static BYTE expected(BYTE old, unsigned mask, unsigned i, unsigned channel, unsigned x, unsigned y) {
  if (!(writes(mask, i) & (1u << channel)))
    return old;
  if (((x ^ y ^ (i * 5 + 1)) >> channel) & 1)
    return 255;
  return additive(mask, i) ? old : 0;
}
static int verifyMasks(unsigned repetitions, bool depth, bool second) {
  constexpr unsigned w = 37, h = 23;
  Probe p(w, h);
  std::string shader = "struct Output {";
  for (unsigned i = 0; i < 8; ++i)
    shader += "float4 o" + std::to_string(i) + ":SV_Target" + std::to_string(i) + ";";
  shader += "}; Output main(float4 p:SV_Position){Output o; uint t=(uint)p.x^(uint)p.y;uint q;";
  for (unsigned i = 0; i < 8; ++i)
    shader += "q=t^" + std::to_string(i * 5 + 1) + "u; o.o" + std::to_string(i) +
              "=float4(q&1u,(q>>1u)&1u,(q>>2u)&1u,(q>>3u)&1u);";
  shader += "return o;}";
  auto code = compile(shader, "ps_5_0");
  ComPtr<ID3D11PixelShader> ps;
  CHECK(p.device->CreatePixelShader(code->GetBufferPointer(), code->GetBufferSize(), nullptr, &ps));
  p.ctx->PSSetShader(ps.Get(), nullptr, 0);
  D3D11_VIEWPORT vp{0, 0, float(w), float(h), 0, 1};
  p.ctx->RSSetViewports(1, &vp);
  ComPtr<ID3D11Texture2D> tex[8], read[8];
  ComPtr<ID3D11RenderTargetView> view[8];
  ID3D11RenderTargetView *views[8];
  for (unsigned i = 0; i < 8; ++i) {
    D3D11_TEXTURE2D_DESC td{};
    td.Width = w;
    td.Height = h;
    td.MipLevels = td.ArraySize = td.SampleDesc.Count = 1;
    td.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    td.BindFlags = D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE;
    CHECK(p.device->CreateTexture2D(&td, nullptr, &tex[i]));
    CHECK(p.device->CreateRenderTargetView(tex[i].Get(), nullptr, &view[i]));
    views[i] = view[i].Get();
    td.Usage = D3D11_USAGE_STAGING;
    td.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    td.BindFlags = 0;
    CHECK(p.device->CreateTexture2D(&td, nullptr, &read[i]));
  }
  ComPtr<ID3D11BlendState> states[256];
  for (unsigned m = 0; m < 256; ++m) {
    D3D11_BLEND_DESC desc{};
    p.blend->GetDesc(&desc);
    desc.IndependentBlendEnable = TRUE;
    const auto standard = desc.RenderTarget[0];
    for (unsigned i = 0; i < 8; ++i) {
      auto &t = desc.RenderTarget[i];
      t = standard;
      t.RenderTargetWriteMask = writes(m, i);
      t.BlendEnable = additive(m, i);
      t.DestBlend = t.DestBlendAlpha = D3D11_BLEND_ONE;
    }
    CHECK(p.device->CreateBlendState(&desc, &states[m]));
  }
  auto draw = [&](unsigned mask) {
    p.ctx->OMSetBlendState(states[mask].Get(), nullptr, ~0u);
    p.ctx->Draw(3, 0);
  };
  for (unsigned round = 0; round < repetitions; ++round) {
    std::fprintf(stderr, "BEGIN MASK SWEEP %u\n", round + 1);
    for (unsigned k = 0; k < 256; ++k) {
      const unsigned mask = (k * 73 + round * 97) & 255;
      const unsigned other = round % 2 ? (mask ^ 255) : ((mask << 1) & 255) | (mask >> 7);
      const float clearColor[] = {0.25f, 0.25f, 0.25f, 0.25f};
      for (auto *v : views)
        p.ctx->ClearRenderTargetView(v, clearColor);
      p.boundary();
      p.ctx->OMSetRenderTargets(8, views, depth ? p.dsv.Get() : nullptr);
      draw(mask);
      if (second)
        draw(other);
      p.boundary();
      p.ctx->OMSetRenderTargets(0, nullptr, nullptr);
      for (unsigned i = 0; i < 8; ++i)
        p.ctx->CopyResource(read[i].Get(), tex[i].Get());
      for (unsigned i = 0; i < 8; ++i) {
        D3D11_MAPPED_SUBRESOURCE data{};
        CHECK(p.ctx->Map(read[i].Get(), 0, D3D11_MAP_READ, 0, &data));
        for (unsigned y = 0; y < h; ++y)
          for (unsigned x = 0; x < w; ++x)
            for (unsigned c = 0; c < 4; ++c) {
              auto want = expected(64, mask, i, c, x, y);
              if (second)
                want = expected(want, other, i, c, x, y);
              BYTE got = static_cast<BYTE *>(data.pData)[y * data.RowPitch + x * 4 + c];
              if (got != want) {
                std::fprintf(stderr, "round %u mask %#x second %#x slot %u (%u,%u) channel %u got %u want %u\n", round,
                             mask, second ? other : 0, i, x, y, c, got, want);
                return 2;
              }
            }
        p.ctx->Unmap(read[i].Get(), 0);
      }
    }
  }
  CHECK(p.device->GetDeviceRemovedReason());
  std::printf("{\"mode\":\"masks\",\"ok\":true,\"depth\":%u,\"draws\":%u,\"repetitions\":%u,\"checked_pixels\":%u}\n",
              unsigned(depth), 1 + unsigned(second), repetitions, w * h * 8 * 256 * repetitions);
  return 0;
}
}

static unsigned number(const char *s, unsigned max) {
  char *end = nullptr;
  unsigned long n = std::strtoul(s, &end, 10);
  if (*end || !n || n > max) fail("invalid positive numeric argument");
  return unsigned(n);
}

// An idle fence would hide the race between device release and the final draw.
static void verifyShutdown() {
  constexpr unsigned count = 24, width = 73, height = 49;
  for (unsigned i = 0; i < count; ++i) {
    Probe p(width, height);
    p.seed(six);
    for (unsigned j = 0; j < 8; ++j) {
      p.start(5);
      p.draw(1);
      p.draw(1 | alt);
      p.boundary();
      Sleep(1);
    }
    p.verify("before device release", six, 1 | alt);
    p.flushOnExit = (i & 1) != 0;
    auto immediate = p.ctx;
    bool deferred = (i & 2) != 0;
    if (deferred) {
      ComPtr<ID3D11DeviceContext> recorder;
      CHECK(p.device->CreateDeferredContext(0, &recorder));
      p.ctx = recorder;
      p.setupDrawState();
    }
    p.start(5);
    for (unsigned j = 0; j < 1 + i / 4 * 32; ++j) {
      p.draw(1);
      p.draw(1 | alt);
    }
    if (i & 4) p.draw(8 | alt);
    if (deferred) {
      ComPtr<ID3D11CommandList> list;
      CHECK(p.ctx->FinishCommandList(FALSE, &list));
      p.ctx = immediate;
      p.ctx->ExecuteCommandList(list.Get(), FALSE);
    }
    CHECK(p.device->GetDeviceRemovedReason());
  }
  std::printf("{\"mode\":\"shutdown\",\"devices\":%u,\"checked_pixels\":%llu,\"ok\":true}\n", count,
              6ull * width * height * count);
}

int main(int argc, char **argv) {
  if (argc == 2 && !std::strcmp(argv[1], "shutdown")) {
    verifyShutdown();
    return 0;
  }
  if (argc > 1 && !std::strcmp(argv[1], "layouts")) {
    if (argc != 3 || (std::strcmp(argv[2], "wide") && std::strcmp(argv[2], "narrow")))
      fail("usage: trim-probe.exe layouts wide|narrow");
    Probe p(89, 53);
    p.verifyLayouts(!std::strcmp(argv[2], "wide"));
    return 0;
  }
  if (argc > 1 && !std::strcmp(argv[1], "masks")) {
    if (argc != 5 || (std::strcmp(argv[3], "depth") && std::strcmp(argv[3], "no-depth")))
      fail("usage: trim-probe.exe masks repetitions depth|no-depth draws");
    return verifyMasks(number(argv[2], 64), !std::strcmp(argv[3], "depth"), number(argv[4], 2) == 2);
  }
  if (argc >= 2 && !std::strcmp(argv[1], "indirect")) {
    if (argc > 3 || (argc == 3 && std::strcmp(argv[2], "paced")))
      fail("usage: trim-probe.exe indirect [paced]");
    Probe p(127, 71);
    p.verifyIndirect(argc == 3);
    return 0;
  }
  if (argc == 2 && !std::strcmp(argv[1], "deferred")) {
    Probe p(19, 13);
    p.verifyDeferred();
    return 0;
  }
  bool verify = argc == 1 || !std::strcmp(argv[1], "verify");
  bool guards = argc > 1 && !std::strcmp(argv[1], "guards");
  bool defaultView = argc > 1 && !std::strcmp(argv[1], "default-dsv");
  if (argc > 10 || (verify && argc > 5) || ((defaultView || guards) && argc > 4))
    fail("usage: trim-probe.exe verify [width height repetitions]\n"
         "       trim-probe.exe deferred\n"
         "       trim-probe.exe shutdown\n"
         "       trim-probe.exe layouts wide|narrow\n"
         "       trim-probe.exe masks repetitions depth|no-depth draws\n"
         "       trim-probe.exe indirect [paced]\n"
         "       trim-probe.exe guards [width height]\n"
         "       trim-probe.exe default-dsv [width height]\n"
         "       trim-probe.exe MODE [width height frames warmup draws fill passes pipelines]\n"
         "       MODE = "
         "trim|manual|full|mixed|no-depth|clear|depth|depth-manual|depth-ps|depth-ps-manual|masked|masked-manual");
  unsigned w = argc > 2 ? number(argv[2], 4096) : (verify || guards || defaultView ? 257 : 3840);
  unsigned h = argc > 3 ? number(argv[3], 4096) : (verify || guards || defaultView ? 131 : 2160);
  unsigned frames = argc > 4 ? number(argv[4], verify ? 128 : 1000) : (verify ? 4 : 300);
  unsigned warm = argc > 5 ? number(argv[5], 1000) : 50;
  unsigned draws = argc > 6 ? number(argv[6], h) : 1;
  Probe p(w, h);
  if (verify)
    p.verifySuite(frames);
  else if (guards)
    p.verifyGuards();
  else if (defaultView)
    p.checkDefaultView();
  else
    p.time(argv[1], frames, warm, draws, argc > 7 ? argv[7] : "checker", argc > 8 ? number(argv[8], 16) : 1,
           argc > 9 ? number(argv[9], 64) : 2);
  return 0;
}
