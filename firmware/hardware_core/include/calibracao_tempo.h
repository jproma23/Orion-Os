// Regra de tempo da calibracao da bussola. Sem Arduino: testavel no host.
// DECISAO (13/12/2026): a calibracao acaba pelo relogio, mesmo sem leitura nova da bussola.
#ifndef CALIBRACAO_TEMPO_H
#define CALIBRACAO_TEMPO_H

#include <stdint.h>

// True quando ja passou `duracao_ms` desde `inicio_ms`.
// Aritmetica sem sinal de 32 bits: aceita a volta do contador do millis().
inline bool calibracaoExpirou(uint32_t agora_ms, uint32_t inicio_ms, uint32_t duracao_ms) {
    return (uint32_t)(agora_ms - inicio_ms) >= duracao_ms;
}

#endif
