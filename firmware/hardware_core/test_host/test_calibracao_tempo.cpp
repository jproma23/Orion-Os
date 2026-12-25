// Teste de host (sem Arduino): o fim da calibracao da bussola vale pelo tempo.
// DECISAO (13/12/2026): a calibracao fecha pelo relogio, mesmo sem leitura nova da bussola.
#include <cassert>
#include "calibracao_tempo.h"

int main() {
    // Antes do fim: ainda nao expirou.
    assert(!calibracaoExpirou(1000UL, 0UL, 25000UL));
    // No instante exato do fim: expirou.
    assert(calibracaoExpirou(25000UL, 0UL, 25000UL));
    // Muito depois do fim: expirou (sem leitura nova, o tempo ainda conta).
    assert(calibracaoExpirou(46000UL, 0UL, 25000UL));
    // Contador do millis() dando a volta: 16 ms depois do inicio, ainda nao expirou.
    assert(!calibracaoExpirou(10UL, 4294967290UL, 25000UL));
    return 0;
}
