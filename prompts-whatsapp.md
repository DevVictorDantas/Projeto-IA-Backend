# Empresta Aí — Registro de Prompts do canal de WhatsApp

Registro, em ordem cronológica, dos pedidos do dono ao Claude Code na fase do canal de WhatsApp (avisos, menu, simulador, WAHA e os ajustes do desafio "Um canal de WhatsApp no Empresta Aí"). Os prompts da especificação continuam em [prompts.md](prompts.md). Os textos estão como foram digitados; conteúdo de `.env`, chaves, telefones e e-mails, se houvesse, apareceria como "[omitido]".

---

## Prompt W01 — WAHA no backend

**Data:** 18/12/2026
**Seções afetadas:** nenhuma (início da conversa sobre o canal)

> Vamos continuar a conversa do Whats APP. Gostaria de implantar uma API não oficial (WAHA) no backend do nosso projeto empresta aí, usando servidores MCP.

**Resultado:** o Claude apresentou as opções de integração (com e sem IA, com e sem MCP).

---

## Prompt W02 — Sem IA: avisos e lista de opções

**Data:** 18/12/2026
**Seções afetadas:** 2, 5, 6, 11 (D72, D74)

> Na verdade, não gostaria de uma IA integrada no inicio, apenas disponibilizar algumas mensagens pro usuário, ou pra pessoa que pegou emprestado. Por exemplo: Se uma pessoa pegou algo emprestado, o sistema enviaria uma mensagem alertando sobre isso. A pessoa que emprestou também receberia. E ficaria também uma lista de opções tipo
>
> Quero emprestar
> Quero pegar emprestado
> Quero reservar
> quero devolver
>
> Tipo isso, o que você me recomenda ? Quero algo relativamente simples, nada muito complexo e que pode ser usado na minha própria máquina para demonstração.

**Resultado:** recomendação de avisos com textos fixos e um menu por palavras-chave, sem IA nem MCP, com o WAHA rodando na máquina do dono (D72, D74); três opções para o menu (só avisos; menu que orienta com links; menu que age pela conversa).

---

## Prompt W03 — Opção B e testes sem chip

**Data:** 18/12/2026
**Seções afetadas:** 11 (D73, D77)

> Prefiro a opção B. No entanto, quanto ao chip de testes, existe alguma forma de fazer o teste e demonstrações locais sem precisar do chip de testes ?

**Resultado:** escolhido o menu que orienta com informação e links para as telas (D77). Proposto o simulador local, que mostra os dois lados da conversa sem número nenhum, ao lado do modo real pelo WAHA (D73).

---

## Prompt W04 — Desenho com simulador e WAHA

**Data:** 18/12/2026
**Seções afetadas:** nenhuma (desenho em `frontend/docs/superpowers/specs/2026-12-18-whatsapp-design.md`)

> concordo, pode escrever o desenho com simulador e WAHA

**Resultado:** desenho escrito com os três modos (desligado, simulador e waha), a fila, os avisos e o menu.

---

## Prompt W05 — Quem recebe resposta

**Data:** 18/12/2026
**Seções afetadas:** 5 (RN135), 11 (D74)

> Só números cadastrados e só palavras-chave.

**Resultado:** o menu responde só a números cadastrados e só às palavras-chave; qualquer outra mensagem é ignorada (RN135).

---

## Prompt W06 — Implementar e passo a passo de teste

**Data:** 18/12/2026
**Seções afetadas:** 2, 3, 4, 5 (RN129–RN139), 6 (HU36–HU39), 8, 9, 10, 11 (D72–D78)

> Pode implementar e depois que fizer, gere um passo a passo de teste

**Resultado:** espec revista (revisão de 18/12/2026), implementação no backend e no frontend (avisos, menu, simulador, Minha conta, WAHA) e o roteiro `TESTE-WHATSAPP.md`.

---

## Prompt W07 — Docker para o WAHA

**Data:** 18/12/2026
**Seções afetadas:** nenhuma (ambiente)

> instale o docker para fazer a parte B rodar com o WAHA

**Resultado:** comandos de instalação do Docker no WSL passados ao dono.

---

## Prompt W08 — Docker instalado

**Data:** 18/12/2026
**Seções afetadas:** nenhuma (ambiente)

> pronto, foi feito

**Resultado:** próximos passos para subir o WAHA.

---

## Prompt W09 — WAHA no ar

**Data:** 18/12/2026
**Seções afetadas:** nenhuma (ambiente)

> rodei

**Resultado:** orientação para abrir o painel do WAHA e conectar o número.

---

## Prompt W10 — Onde fica a chave da API

**Data:** 18/12/2026
**Seções afetadas:** nenhuma (ambiente)

> onde coloco a api key ?
>
> [imagem anexada: captura de tela do painel do WAHA]

**Resultado:** explicado onde informar a `WAHA_API_KEY` no painel (o valor fica só no `.env`).

---

## Prompt W11 — Número conectado

**Data:** 18/12/2026
**Seções afetadas:** nenhuma (teste manual)

> pronto, conectado. O que devo fazer agora para testar ?

**Resultado:** roteiro do teste com o número real (parte B do `TESTE-WHATSAPP.md`).

---

## Prompt W12 — Mensagem não enviada

**Data:** 18/12/2026
**Seções afetadas:** nenhuma (correção no envio pelo WAHA)

> Fiz o empréstimo, mas não foi enviada a mensagem

**Resultado:** investigada e corrigida a falha no envio pelo WAHA.

---

## Prompt W13 — Envio funcionando

**Data:** 18/12/2026
**Seções afetadas:** nenhuma (teste manual)

> Certo. Agora foi enviado. Vou fazer o mesmo teste novamente.

**Resultado:** teste repetido pelo dono.

---

## Prompt W14 — Encerrar a sessão de testes

**Data:** 18/12/2026
**Seções afetadas:** nenhuma

> Certo. Por enquanto, vamos finalizar. Vou fazer o commit  e push manualmente e testo novamente em outro PC em casa. Derrube todos os serviços

**Resultado:** API, frontend e WAHA parados.

---

## Prompt W15 — Subir de novo para testar

**Data:** 21/12/2026
**Seções afetadas:** nenhuma (teste manual)

> Vamos subir novamente o projeto. Quando fizer, pode abrir no navegador pra conectar novamnete o wpp e fazermos os testes.

**Resultado:** sistema e WAHA no ar e painel aberto para reconectar o número.

---

## Prompt W16 — Resposta ao contato sem conta

**Data:** 21/12/2026
**Seções afetadas:** 5 (RN136)

> Para usar o menu, crie sua conta em http://localhost:5173/criar-conta e informe este telefone em Minha conta.
>
> Quando a pessoa não tem conta criada, ele nem gera ou ao menos avise que o menu é é quem tem intenção de cadastrar e também emprestar objetos.

**Resultado:** a resposta ao número que é só contato passou a explicar que o menu é para quem tem conta e quer cadastrar, emprestar, pedir e reservar objetos (RN136).

---

## Prompt W17 — Contato sem conta quer acompanhar

**Data:** 21/12/2026
**Seções afetadas:** nenhuma (pergunta)

> Aí lhe faço uma pergunta: E se a pessoa quiser apenas acompanhar o emprestimo, levando em consideração que o sistema também permite empréstimos avulsos sem conta criada.

**Resultado:** proposta: o contato sem conta recebe pelo menu a lista do que pegou emprestado e está em aberto.

---

## Prompt W18 — Compatibilidade com o que existe

**Data:** 21/12/2026
**Seções afetadas:** nenhuma (pergunta)

> Essa sua opção vai funcionar com a que já existe hoje ?

**Resultado:** confirmado que a lista convive com o convite para criar a conta (sem nada em aberto, só o convite).

---

## Prompt W19 — Lista por comunidade

**Data:** 21/12/2026
**Seções afetadas:** 5 (RN136), 6 (HU37), 9, 11 (D79)

> pode implementar, mostrando tudo junto por comunidade

**Resultado:** o contato sem conta recebe, para MENU e 1 a 4, o que pegou emprestado e está em aberto, agrupado por comunidade, com o convite para criar a conta (RN136, D79; revisão de 21/12/2026).

---

## Prompt W20 — Comparativo com o desafio

**Data:** 22/12/2026
**Seções afetadas:** nenhuma (análise)

> [arquivo anexado: empresta_ai_whatsapp.pdf — "Desafio: um canal de WhatsApp no Empresta Aí"]
>
> Ressalva sobre o material do trabalho (canal de WhatsApp no Empresta Aí)
>
> Pessoal, em alguns trechos o PDF fala em "repositório do laboratório" e cita arquivos como docker-compose.yml, whatsapp_mcp/server.py, sistema/notificador.py, .mcp.json e o exemplo do OS Ágil.
>
> Não vai haver repositório do laboratório. Onde o texto mencionar esse repositório ou esses arquivos, considerem o projeto de vocês: o que cada um montou nas aulas de WhatsApp e o próprio Empresta Aí. Os nomes de arquivo servem só de referência e não são obrigatórios.
>
> Continua valendo sem mudança: objetivo e avaliação (seção 2), WAHA (4), ideias, arquitetura, cuidados, perguntas da spec e operação (5 a 9). A seção 3 ("O que vocês já têm") é a que mais cita esse repositório. Leiam como uma lista das peças que o projeto de vocês precisa ter: WAHA rodando, envio com as travas, cliente no backend e testes sem WhatsApp.
>
> Com base nessa proposta, faça um comparativo de como está hoje funcionando essa parte do WPP e veja os ajustes que devem ser feitos. Me comunique antes.

**Resultado:** comparativo entre o canal implementado e o desafio, com a lista de ajustes recomendados (lembretes automáticos, travas de envio, canal fora do ar visível, avisos no app, retenção, consentimento do contato, webhook sem repetição, documentação), apresentado ao dono antes de qualquer mudança.

---

## Prompt W21 — Ajustes do desafio e tela "Sobre"

**Data:** 22/12/2026
**Seções afetadas:** cabeçalho, resumo, 2, 3, 4, 5 (RN129, RN132, RN133, RN135, RN138, RN139, RN145–RN153), 6 (HU36, HU42, HU43), 7, 8, 9, 10, 11 (D73, D74, D75, D78, D86–D91), 12

> O chip de teste não vai existir, vai continuar sendo meu pessoal por enquanto.
>
> Os demais, faça o que você recomendou. Além disso tudo, monte uma breve apresentação dentro do próprio sistema um menu chamado "sobre" onde consta um resumo de tudo que é possível fazer no sistema e também dando um "guia"

**Resultado:** sem chip de testes (D73 e D75 revistas: o WAHA continua no número pessoal, com o risco aceito e mitigado). Nas escolhas apresentadas, o dono ficou com o consentimento do contato pela caixa desmarcada "A pessoa concordou em receber avisos pelo WhatsApp", os prompts num arquivo separado (este), o lembrete 2 dias antes, a janela das 9h às 20h e os avisos de atraso no 1º, no 4º e no 7º dia, no máximo 3. Espec revista (revisão de 22/12/2026, canal de WhatsApp — desafio), com as perguntas da seção 8 do desafio respondidas na seção 12; desenho em `frontend/docs/superpowers/specs/2026-12-22-whatsapp-desafio-design.md`; implementação dos lembretes, das travas, das telas e da tela "Sobre".
