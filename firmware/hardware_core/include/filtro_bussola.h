// Diz se a bussola esta boa para guiar a reta. Sem Arduino: testavel no host.
//
// DECISAO (dono, 25/12/2026): so os encoders guiam a reta enquanto a bussola
// oscilar; ela volta quando ficar estavel. Medido nesse dia com o robo PARADO:
// rumo de 12 a 149 graus em 25 s, com `rumo_valido` verdadeiro o tempo todo.
//
// So da para julgar PARADO (andando o rumo muda de verdade): o filtro junta uma
// leitura a cada INTERVALO_MS e confia quando a janela inteira cabe em
// LIMIAR_GRAUS. Andando, vale o ultimo veredito. O limiar e o mesmo do filtro
// do Pi (`FiltroBussola`, fusao_sensores.py); a diferenca e que aqui a bussola
// nasce SEM confianca, porque daqui sai comando para as rodas.
#ifndef FILTRO_BUSSOLA_H
#define FILTRO_BUSSOLA_H

#include <math.h>
#include <stdint.h>

namespace orion {

class FiltroBussola {
 public:
  static constexpr uint32_t INTERVALO_MS = 500;
  static constexpr uint8_t AMOSTRAS = 24;  // 24 x 0,5 s = 12 s parado
  static constexpr float LIMIAR_GRAUS = 6.0f;

  // Chamar em todo loop(); ela mesma respeita INTERVALO_MS.
  void observar(bool valido, float rumo, bool parado, uint32_t agoraMs) {
    if (!valido) {
      _n = 0;
      _confiavel = false;
      return;
    }
    if (!parado) {
      _n = 0;
      return;
    }
    if (_n > 0 && static_cast<uint32_t>(agoraMs - _ultimaMs) < INTERVALO_MS) return;
    _ultimaMs = agoraMs;

    // Tudo e medido a partir da primeira leitura da janela, pelo lado mais
    // curto: 359 e 1 grau sao vizinhos.
    if (_n == 0) {
      _pivo = rumo;
      _min = _max = 0.0f;
    }
    float desvio = _diferenca(rumo, _pivo);
    if (desvio < _min) _min = desvio;
    if (desvio > _max) _max = desvio;
    _n++;

    if (_max - _min > LIMIAR_GRAUS) {
      // Saiu da faixa: perde a confianca e a prova recomeca desta leitura.
      _confiavel = false;
      _pivo = rumo;
      _min = _max = 0.0f;
      _n = 1;
    } else if (_n >= AMOSTRAS) {
      _confiavel = true;
      _pivo = rumo;
      _min = _max = 0.0f;
      _n = 1;
    }
  }

  bool confiavel() const { return _confiavel; }

 private:
  static float _diferenca(float a, float b) {
    return fmodf(a - b + 540.0f, 360.0f) - 180.0f;
  }

  bool _confiavel = false;
  uint8_t _n = 0;
  uint32_t _ultimaMs = 0;
  float _pivo = 0.0f;
  float _min = 0.0f;
  float _max = 0.0f;
};

}  // namespace orion

#endif
