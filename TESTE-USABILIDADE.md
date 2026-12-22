# Teste de uso do Empresta Aí

Roteiro para ver pessoas de fora usando o sistema **sem nenhuma explicação**. Serve para descobrir onde elas
travam, e é um material que pode ir para a apresentação.

- **Duração:** cerca de 1 hora no total. Cada pessoa leva de 10 a 15 minutos.
- **Participantes:** 3 a 5 pessoas que nunca viram o sistema. Se der, misture idades e familiaridade com
  tecnologia. Cinco pessoas já mostram a maior parte dos problemas.

## Antes de começar

1. Suba o projeto com o banco de teste (`empresta_ai_manual`), com o WhatsApp desligado ou no simulador.
2. Prepare os dados:
   - a comunidade "Condomínio Jardim", com **victor** (administrador) e **ana** (membro);
   - o victor com 3 objetos (Furadeira, O Hobbit, Catan) e a Furadeira emprestada à Ana;
   - a ana com 1 objeto (Barraca de camping).
3. Abra o navegador numa janela anônima, já na tela de entrar. Use uma janela por participante.
4. Tenha à mão esta folha e o cronômetro do celular.

## O que dizer à pessoa, e só isso

> "Este é um sistema para controlar objetos que a gente empresta. Vou te pedir algumas tarefas. Não existe
> resposta errada: quem está sendo testado é o sistema, não você. Tente pensar em voz alta, dizendo o que
> está procurando. Eu não vou poder ajudar durante as tarefas."

Durante as tarefas, **não aponte, não explique e não diga "quase"**. Se a pessoa travar por mais de 2 minutos,
marque "não concluiu" e passe para a próxima.

## Tarefas

Entregue uma por vez, em papel ou lida em voz alta.

| # | Perfil | Tarefa (como dizer) | Concluída quando |
|---|--------|---------------------|------------------|
| 1 | Visitante | "Crie uma conta para controlar as coisas que você empresta." | Entra no Início com o uso pessoal |
| 2 | Dono (a conta nova) | "Cadastre a sua bicicleta." | O objeto aparece em Meus objetos |
| 3 | Dono | "Você emprestou a bicicleta hoje para o seu primo Pedro, por 10 dias. Registre isso." | O empréstimo aparece em Emprestei |
| 4 | Dono | "O Pedro também quer acompanhar pelo sistema. Faça o que for preciso para ele ter acesso." | O código de convite é gerado |
| 5 | Dono | "O Pedro devolveu hoje, com um arranhão. Registre a devolução." | Situação Devolvido, estado de retorno informado |
| 6 | Membro (entrar como **ana**) | "Veja o que o pessoal do condomínio empresta e peça o jogo Catan por uma semana." | O pedido aparece em Meus pedidos |
| 7 | Dono (entrar como **victor**) | "Alguém pediu um objeto seu. Aceite e registre que você entregou." | O empréstimo é criado pelo pedido |
| 8 | Quem pegou (entrar como **ana**) | "Você já devolveu a furadeira. Avise o dono pelo sistema." | Devolução informada com foto |
| 9 | Qualquer | "Troque a sua senha." | Mensagem "Senha alterada" |

As tarefas 6 a 8 usam as contas preparadas. Entregue o login e a senha escritos num papel.

## O que observar em cada tarefa

- **Onde a pessoa clicou primeiro.** Se não foi no lugar certo, o nome ou o lugar do botão não comunica.
- **Hesitações:** mais de 5 segundos parada, rolando a tela ou abrindo menus ao acaso.
- **Frases ditas em voz alta:** anote do jeito que a pessoa falou. Ex.: "o que é contato?", "cadê o salvar?".
- **Erros de validação** que apareceram, e se a pessoa entendeu a mensagem.
- **Desistências** (tarefa não concluída em 2 minutos).

## Folha de anotação (uma por participante)

```
Participante: ____  Idade aproximada: ____  Usa apps no dia a dia? ( ) pouco ( ) médio ( ) muito

Tarefa | Concluiu? (S/N/com dificuldade) | Tempo | Onde travou / o que disse
-------|---------------------------------|-------|---------------------------
  1    |                                 |       |
  2    |                                 |       |
  3    |                                 |       |
  4    |                                 |       |
  5    |                                 |       |
  6    |                                 |       |
  7    |                                 |       |
  8    |                                 |       |
  9    |                                 |       |

No fim, pergunte:
- De 1 (muito difícil) a 5 (muito fácil), quanto foi fácil usar? ____
- O que foi mais confuso? ______________________________________
- Você usaria isto para controlar o que empresta? Por quê? _____
```

## Depois dos testes

1. Junte as folhas numa tabela: a tarefa, quantos concluíram e o tempo médio.
2. Liste os problemas que apareceram com **2 ou mais pessoas**. Esses são os que valem corrigir primeiro.
3. Para cada problema, anote:
   - a tela;
   - o que a pessoa esperava;
   - o que o sistema fez.
4. Para a apresentação, um bom resumo é:
   - "X de 5 pessoas concluíram todas as tarefas sem ajuda";
   - a nota média de facilidade;
   - os 3 problemas encontrados;
   - o que foi corrigido depois.
