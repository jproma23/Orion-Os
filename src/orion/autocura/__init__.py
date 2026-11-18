"""Autocura: o robo se conhecer, reconhecer o que plugam nele e se consertar.

Pedido do dono (2026-11-17): *"vamos fazer auto cura, ele mesmo podera mexer
em seus codigos para atualizar seus sistemas; para isso ele precisa entender
todos os sistemas internos dele"*, *"quero colocar um modulo nele tipo um
MPU6050 e pedir para ele reconhecer e configurar e ele sozinho fazer"*, *"ou
um dispositivo USB"*, *"quero lhe dar poderes sobre seus sistemas"*.

Em degraus, sempre com volta (EDR-0039):

1. `inventario`  - se conhecer: maquina, codigo, servicos, USB, I2C, saude.
2. `dispositivos` - reconhecer o que plugam e ligar sozinho o que e so leitura.
3. `medico` + `oficina` - ler os proprios erros, escrever um conserto, testa-lo
   num branch separado e so aplicar com a aprovacao do dono; o guarda
   (`tools/guarda_autocura.py`) desfaz se ele nao voltar saudavel.
"""
