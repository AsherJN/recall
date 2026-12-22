/* Makes textures with initial data as fast as it can, so that the graphics layer's upload path has a
 * Metal blit encoder open on this thread for a good part of the time, until the process is killed.
 * tests/engines/quit_uploading.py kills it the way Recall's Quit does and looks for Metal's abort. */
#define COBJMACROS
#include <windows.h>
#include <d3d11.h>
#include <stdio.h>

#define SLICES 512

int main(void)
{
    static unsigned char texels[4 * 4 * 4];
    static D3D11_SUBRESOURCE_DATA data[SLICES];
    D3D11_TEXTURE2D_DESC desc = {4, 4, 1, SLICES, DXGI_FORMAT_R8G8B8A8_UNORM, {1, 0}, D3D11_USAGE_IMMUTABLE,
                                 D3D11_BIND_SHADER_RESOURCE, 0, 0};
    D3D_FEATURE_LEVEL wanted = D3D_FEATURE_LEVEL_11_0, got;
    ID3D11DeviceContext *context;
    ID3D11Device *device;
    unsigned long long made = 0;
    HRESULT hr;
    int i;

    hr = D3D11CreateDevice(NULL, D3D_DRIVER_TYPE_HARDWARE, NULL, 0, &wanted, 1, D3D11_SDK_VERSION, &device, &got, &context);
    if (FAILED(hr))
    {
        printf("no_device=%08lx\n", (unsigned long)hr);
        return 2;
    }
    for (i = 0; i < SLICES; i++)
    {
        data[i].pSysMem = texels;
        data[i].SysMemPitch = 4 * 4;
    }
    printf("ready\n");
    fflush(stdout);
    for (;;)
    {
        ID3D11Texture2D *texture;

        texels[0] = (unsigned char)made;
        hr = ID3D11Device_CreateTexture2D(device, &desc, data, &texture);
        if (FAILED(hr))
        {
            printf("create_failed=%08lx after=%llu\n", (unsigned long)hr, made);
            return 3;
        }
        ID3D11Texture2D_Release(texture);
        made++;
    }
}
