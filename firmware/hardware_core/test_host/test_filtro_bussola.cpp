// Teste de host (sem Arduino): a bussola so guia a reta depois de provar que
// esta estavel com o robo parado.
#include <cassert>
#include "filtro_bussola.h"

using orion::FiltroBussola;

// Leituras REAIS do Atom PARADO, uma por segundo (25/12/2026, 18:4x).
static const float PARADO_25_12[] = {47.4f,  67.4f,  110.2f, 132.0f, 133.4f, 136.3f, 139.5f,
                                     46.4f,  64.6f,  79.3f,  109.2f, 130.5f, 138.9f, 137.1f,
                                     12.4f,  72.4f,  83.5f,  116.6f, 130.7f, 149.4f, 116.5f,
                                     28.6f,  58.4f,  78.0f,  114.4f};
static uint32_t agora = 0;

static void firme(FiltroBussola& f, float rumo, int segundos) {
    for (int i = 0; i < segundos * 10; i++) {
        agora += 100;
        // ruido de 1 grau, passando pelo norte
        float r = rumo + ((i % 2) ? 0.5f : -0.5f);
        f.observar(true, r < 0 ? r + 360.0f : r, true, agora);
    }
}

static void oscilar(FiltroBussola& f) {
    for (float rumo : PARADO_25_12) {
        for (int i = 0; i < 10; i++) {
            agora += 100;
            f.observar(true, rumo, true, agora);
        }
    }
}

int main() {
    {   // Nasce SEM confianca, e as leituras de 25/12 nunca a conquistam.
        FiltroBussola f;
        assert(!f.confiavel());
        for (float rumo : PARADO_25_12) {
            for (int i = 0; i < 10; i++) {
                agora += 100;
                f.observar(true, rumo, true, agora);
                assert(!f.confiavel());
            }
        }
    }
    {   // Firme pela janela inteira: passa a valer, inclusive em volta do norte.
        FiltroBussola f;
        firme(f, 0.0f, 5);
        assert(!f.confiavel());
        firme(f, 0.0f, 10);
        assert(f.confiavel());
        // Comecou a oscilar: perde; firmou de novo: volta.
        oscilar(f);
        assert(!f.confiavel());
        firme(f, 90.0f, 15);
        assert(f.confiavel());
    }
    {   // Andando o rumo muda de verdade: vale o ultimo veredito.
        FiltroBussola f;
        firme(f, 90.0f, 15);
        for (int i = 0; i < 300; i++) {
            agora += 100;
            f.observar(true, static_cast<float>((i * 7) % 360), false, agora);
        }
        assert(f.confiavel());
    }
    {   // Rumo invalido (sem leitura, calibrando): perde e precisa provar de novo.
        FiltroBussola f;
        firme(f, 90.0f, 15);
        f.observar(false, 0.0f, true, agora);
        assert(!f.confiavel());
    }
    {   // Contador do millis() dando a volta nao trava o filtro.
        FiltroBussola f;
        agora = 4294960000UL;
        firme(f, 90.0f, 20);
        assert(f.confiavel());
    }
    return 0;
}
