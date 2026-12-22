"""Avisos e menu pelo WhatsApp (WAHA + simulador).

- telefone: normalização (só dígitos, DDI 55) e variantes com/sem o 9º dígito;
- fila: modo (WHATSAPP_MODO), fila mensagem_whatsapp, descadastro (SAIR/VOLTAR), busca de conta e
  contatos pelo telefone (fora do RLS) e links para o frontend;
- avisos: mensagens dos eventos de empréstimo e de pedido, enfileiradas na transação da ação;
- transporte: simulador (não sai nada) e WAHA (HTTP);
- envio: entrega das pendentes, em segundo plano, com as travas do WhatsApp real (lista de
  destinos permitidos, uma por vez com intervalo, limite por número, esperas, pausa por bloqueio,
  sessão do WAHA) e a retenção das mensagens antigas;
- logs: filtro que tira telefone e chatId das linhas de log.
"""
