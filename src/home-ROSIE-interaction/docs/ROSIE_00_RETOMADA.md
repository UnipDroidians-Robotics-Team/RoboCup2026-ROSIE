# ROSIE — Ponto de retomada entre conversas

## Checkpoint — versão validada pela equipe em 17/11/2026

- O responsável informou conclusão de **100% do Personal Recognition e 100% da Verbal Interaction** nos testes realizados pela equipe. Este registro é um relato do usuário; não representa validação das demais provas ou auditoria independente dos resultados.
- Whisper e Qwen3-1.7B remotos na Pandora; consultas assíncronas com tratamento de timeout e descarte de resultados antigos. Comandos e falas recebidos durante ocupação não ficam aguardando execução posterior.
- Velocidade de fala em **0,85x**. Stop/cancel continuam prioritários na Interaction; o microfone permanece bloqueado durante a fala do robô. Cancelamento de movimento depende de confirmação do módulo executor.
- Os PDFs oficiais ficam na Área de Trabalho, em `ROSIE PDFs Oficiais`, organizados por tarefa e execução; configurações explícitas de diretório prevalecem.
- Commit diretamente na `main` autorizado pelo responsável para preservar esta versão. Alterações locais de `ros2/rosie_face` ficam fora deste checkpoint.

> **Leia antes de desenvolver.** Documento de transferência, atualizado em **06/11/2026**. Esta é uma fotografia do estado conhecido; confirme HEAD e testes no ZIP/repositório atual antes de modificar código.

## Retomada — correcao de encerramento do TTS (07/11/2026)

- **Ultimo HEAD confirmado no NUC por print:** `9582eb0` (`fix: guard uncertain manipulation action results`), branch `test/interaction-field-validation`, push concluido e sem alteracoes pendentes. Compilacao ROS 2 Humble com quatro pacotes concluida. A suite de 1.411 testes foi aprovada localmente na rodada anterior; o print mais recente confirma o build/commit, nao repete a saida da suite.
- **Falha de voz reproduzida em logs anteriores:** `Ctrl+C` com Piper ativo causava tentativa de publicar `/rosie/interaction/speaking` durante shutdown ROS, provocando `publisher's context is invalid`. Corrigir somente no TTS da Interaction para nao mascarar encerramento; se erro de publicacao ocorrer com ROS ativo, continuar reportando o erro.
- **Esta entrega:** patch incremental de `tts_node.py`, teste de regressao da interrupcao e este checkpoint. **Nao foi aplicado no NUC nem comitado neste momento.** Validar suite no NUC e o encerramento do launch com e sem resposta TTS em andamento.
- **Nao afirmar que resolveu o STT parar de escutar:** o incidente intermitente e testes prolongados seguem pendentes. Nao alterar cooldown padrao (6 s); `ROSIE_STT_COOLDOWN_SECONDS=1.5` continua somente opcao experimental. Nao modificar modelos ou parametros de ruido sem evidencias.
- **Git/equipe:** prefixos `fix:`, `test:`, `docs:` sem escopo entre parenteses. Sem alteracoes na Face, no repo de Joao ou nos repos de Ricardo.

## Atualizacao mais recente — watchdog de Manipulation no NUC (07/11/2026)

> **Base para aplicar o proximo patch:** branch `test/interaction-field-validation` limpa, HEAD **`1f619cc`**, ja sincronizado pelo Salomao. `main`/PR #10 e tag `interaction-theory-rc1` congeladas. Este patch **ainda nao foi executado nem commitado no NUC**; os testes locais simulados nao substituem a verificacao em ROS 2 Humble.

- **Testes que o NUC ja aprovou:** 1.402 testes unitarios e build ROS 2 de quatro pacotes; quatro clientes de Manipulation criados, ausencia de servidores detectada; quatro Action Servers simulados com Goal/Feedback/Result negativo, sucesso e cancelamento (8/8), rejeicao de Goals (4/4), resultado atrasado e retomada com Result posterior (4/4). Nenhuma Action fisica foi executada.
- **Falha arquitetural identificada:** `get_result_async()` pode nunca receber resposta; o codigo antigo mantinha busy indefinidamente e silenciosamente. Falhas na leitura da confirmacao do Goal ou do Result tambem podiam liberar algumas Actions sem saber se ainda estavam em movimento. Corrigir **somente na Interaction**, sem tocar em Manipulation (Joao).
- **Correcao desta entrega:** watchdog de inatividade para as quatro Actions, `ROSIE_MANIPULATION_SILENCE_TIMEOUT_SECONDS` (padrao conservador **180 s**, `0` desativa), renovado por recebimento do Goal e Feedback. Ao exceder o prazo, informa estado desconhecido e tenta cancelar uma unica vez; **NAO libera busy nem chama callback terminal** sem `Result` confirmado. Falhas de leitura de Goal/Result tambem sao tratadas como incertas.
- **Regra de seguranca:** solicitar cancelamento nao e prova de cancelamento. Com `Result` terminal posterior, o estado normal e liberado; se nunca vier, permanece bloqueado e requer verificacao operacional/hardware pelo responsavel antes de reiniciar o processo. Nao adicionar reset automatico cego. No NUC sem hardware, nao testar desbloqueio forcado como prova fisica.
- **Evidencia deste pacote:** 1.411 testes Python locais em mock (Python 3.13), OK, sem falhas, sintaxe compativel com 3.10; confirmar novamente no NUC. Nenhum commit nem push remoto realizado pelo pacote.
- **Git/equipe:** mensagens seguem `fix: descricao`, `test: descricao`, `docs: descricao` (SEM `(interaction)`), branch de testes `test/interaction-field-validation`; PR com revisao antes de `main`. Não desenvolver Face, nem alterar repositorios de Joao/Ricardo.
- **Outras pendencias:** STT/TTS/Qwen3 em conversas prolongadas; testes com ruido simulado e microfone oficial em ambiente real; validacao real dos outros servidores de Navigation/Vision/Manipulation; confirmacao com Joao de destinos `tray_point_*` e com Ricardo de `NavigateToLocation`. Cooldown STT 1,5 s continua **experimental**.

## Atualizacao — validacao NUC, 07/11/2026 (prevalece sobre o historico abaixo)

- **Repositorio:** `home-ROSIE-interaction`, branch `test/interaction-field-validation` no NUC (`$HOME/ROSIE/src/`). **Ultimo commit confirmado no remoto:** `2587d0d` (`fix(interaction): tolerate unavailable navigation interfaces`); base teorica congelada: `main`/PR #10 e tag `interaction-theory-rc1`. Confirmar `git status`/HEAD apos aplicar este patch; nao assumir que o patch ja foi comitado.
- **Escopo:** somente Interaction pode ser alterada; `home-ROSIE-manipulation` e responsabilidade de Joao, Navigation e Vision de Ricardo; nenhuma alteracao de Face.
- **Ambiente:** apenas NUC, sem hardware/microfone oficial da equipe. ROS 2 Humble, Qwen3, Whisper e Piper iniciaram; perguntas STT→Qwen3→TTS testadas; ruido da arena, longa duracao e latencia final ainda pendentes. Cooldown `ROSIE_STT_COOLDOWN_SECONDS=1.5` foi **experimental**, nao alterou o padrao em codigo.
- **Manipulation:** `rosie_manipulation_interfaces` no NUC (repositorio do Joao `db51534`), quatro Actions compiladas/importadas; clientes ROS 2 criados, servidores fisicos ausentes; chamadas sem servidor recusadas sem tarefa ativa; `PickObject`, `PlaceObject`, `PickAndPlace` e `PickAndPlaceMany` com servidores simulados receberam Goals e reportaram falhas/parcialidade. Nao equivale a homologacao no hardware.
- **Defeito comprovado:** `PickAndPlaceMany` devolvia callback `succeeded` para `STATUS_SUCCEEDED` mesmo com `result.success=False`, entrega parcial. Este patch corrige **apenas a classificacao na Interaction**, exige sucesso sem erro, sem objeto retido e entrega completa quando `count>0`. Testes de regressao foram ampliados; **1.402 testes OK em simulacao local (Python 3.13)**. Reexecutar no NUC/ROS Humble antes de commitar.
- **Pendente:** modos de falha e cancelamento das Actions, integracao com outros modulos, estabilidade e audio no microfone oficial. `NavigateToLocation` nao existe na versao Navigation disponivel no NUC; conferir contrato com Ricardo. `PlaceObject` aceita tray points apenas em fluxo guardado na Interaction, mas a documentacao da Manipulation lista `table/person`; pedir confirmacao a Joao sem mudar seu repo.
- **Checkpoint de testes:** `docs/ROSIE_02_CHECKLIST.md` tem adendo da mesma data. Manter os historicos antigos abaixo apenas para rastreabilidade; nao trata-los como estado atual.

## Identidade e fonte da verdade

- Projeto: **UnipDroidians | RoboCup@Home 2026**; robô: **ROSIE**.
- Responsável por Interaction: **Salomão**; Visão e Navegação: **Ricardo**; Manipulação: **João**.
- Repositório: `home-ROSIE-interaction`; branch de trabalho: `feature/interaction-intents`.
- **HEAD verificado no ZIP `home-ROSIE-interaction(6).zip`: `10808b7`**, mensagem `feat: return restaurant orders to bar and announce to barman`.
- **1.050/1.050 testes automatizados (simulados) aprovados**, reexecutados no ZIP nesta transferência.
- No ZIP, `git status --short --branch` mostrou `## feature/interaction-intents` (sem alterações locais).
- **Atenção Git:** o ZIP contém `origin/main`, mas **não há ref `origin/feature/interaction-intents`**. Isso não comprova o estado do GitHub agora; antes de confiar no backup remoto, conferir a privacidade do repositório e fazer `git push -u origin feature/interaction-intents` (sem PR prematuro).
- Prazo registrado: **16/11/2026 — Interaction pronta para testes integrados**; viagem da equipe prevista para **22/11/2026**.

## Estado atual em uma linha

**Restaurant etapas 1–5 implementadas em código e simulações**: início no bar, cadastro de pose via TF + AddLocation, detecção de aceno e abordagem, cadastro de mesa, coleta/validação/confirmacão de pedido de 1–3 itens sem Wake Word, retorno ao bar via Navigation e anúncio do pedido pelo TTS. **Próxima etapa: coletar produtos com Manipulação; depois retornar à mesa, entregar e concluir relatórios.**

## PRÓXIMA AÇÃO (não antecipar etapas)

1. Abrir o ZIP mais recente e conferir `git status --short --branch`, `git log -3 --oneline`.
2. Ler `restaurant_executor.py`, `restaurant_procedure.py`, `manipulation_request.py`, `object_manipulation_executor.py` e testes correspondentes.
3. Conectar a coleta ao bar, respeitando a confirmação do pedido e a chegada **real** pelo `Result` da Action de navegação.
4. Usar `PickAndPlaceMany` apenas com classes/quantidades permitidas e integrações confirmadas; nunca tratar `object_id` textual da Visão como ID inteiro da Manipulação; não mover o braço automaticamente por receber imagem.
5. Lidar com cancelamento, feedback, falha, timeout, entrega parcial e resposta terminal da Action, sem liberar tarefas físicas cedo demais.
6. Testar com `PYTHONPATH=ros2/interaction_pkg python3 -m unittest discover -s ros2/interaction_pkg/test -p 'test_interaction*.py' -q` e `git diff --check`; aplicar patch incremental, registrar commit e atualizar estes documentos.
7. Registrar progresso real e bloqueios; não confundir **testes simulados** com **hardware validado**.

## Restrições não negociáveis

- O usuário **não autorizou mudar a ordem**: concluir procedimentos → escuta contextual e Verbal Interaction → PDFs/validações/documentação → revisão/PR para `main` → **face como última etapa**.
- Cada prova inicia **individualmente** (launch / voz / Service), **sem fila automática**; mantém Interaction disponível e respeita cancelamento/controle global.
- A ROSIE deve responder ordens com confirmação e avisos de estado, falando em inglês na competição; nas respostas contextuais (como pedidos) **não exigir Wake Word** depois do TTS correspondente.
- A saída do TTS não é prova de que a pessoa entendeu; `Action` aceite/feedback também não prova conclusão — aguardar **Result**.
- Interfaces de Visão/Navegação pertencem ao Ricardo e de Manipulação ao João; não editar repositórios desses subsistemas sem alinhamento.
- O **microfone oficial ainda não está disponível**; não bloquear implementação simulada, mas deixar configuração do STT/Whisper para a validação no equipamento.
- PR somente quando a revisão final indicar que é hora; preservar desenvolvimento privado antes da competição.
- Dados em `ros2/interaction_pkg/rosie_interaction/` e contratos do código prevalecem sobre resumos antigos. Se houver divergência, **apontar e reconciliar**, não inventar.

## Integrações/serviços-chave já existentes

- ROS 2 Humble / Ubuntu 22.04; Python 3.10.
- Recebimento de JPEG/boxes **realmente testado** entre Visão e Interaction via `/rosie/interaction/submit_evidence` (`rosie_evidence_interfaces/srv/SubmitEvidence`); PDFs pessoais e de objetos foram exportados em teste real.
- Objetos da Visão: `/rosie/vision/objects` (JSON em `std_msgs/String`) com `name`, `category`, `object_id` textual e `track_id` temporário. Pessoas: `/rosie/vision/persons`.
- Abordagem: `/rosie/vision/approach_raised_hand`; navegação: `/rosie/navigation/navigate_to_location`; Manipulação: `/rosie/manipulation/pick_and_place_many`.
- `AddLocation` usa `/rosie/maps/add_location`, com coordenadas de TF recente e `source="manual"`, conforme o Map Manager. Requer mapa semântico ativo; a comunicação no hardware ainda precisa ser validada.
- Feedback `target_lost` já possui aviso verbal em FollowPerson.

## Como iniciar uma NOVA conversa

Cole esta instrução e anexe o ZIP atualizado do repositório e estes documentos:

> Sou o Salomão, responsável pela Interaction da ROSIE da UnipDroidians. Continue estritamente a partir de `docs/ROSIE_00_RETOMADA.md`, `docs/ROSIE_01_DECISOES.md` e `docs/ROSIE_02_CHECKLIST.md`. Primeiro confira o commit, o estado do Git e execute os testes; não confunda simulação com hardware validado. Não altere a ordem do planejamento nem gere código com base em versões antigas. Estávamos na etapa 6 do Restaurant, após o commit `10808b7` com 1.050 testes. Se o ZIP atual tiver commit mais novo, ele prevalece e deve ser confrontado com o checklist.


<!-- VOICE_UPGRADE_2026_11_08 -->
## Checkpoint de voz — 08/11/2026 (NUC, somente equipamento disponível)

- Branch: `test/interaction-field-validation`; HEAD de base exigida para aplicar o kit: `743bb42`.
- Teste A: `ROSIE_STT_COOLDOWN_SECONDS=2.0` **não resolveu** isoladamente reconhecimento/latência. Não tratar cooldown como causa única.
- Fonte: `stt_node.py` (wake word: `rosie`, `rose`); patch em avaliação acrescenta grafias `rosy`, `rozy` e diagnóstico opcional de descarte.
- Próxima comparação controlada: Whisper `tiny.en` vs `base.en` usando o **mesmo áudio**. Não escolher modelo maior sem medir desempenho no NUC.
- Primeira pergunta: Qwen3 demorou ~7,6s no processamento do exemplo; demais prompts variaram. Avaliar aquecimento inicial sem modificar o comportamento das demais provas.
- Proteção: TTS `speaking=true` continua bloqueando o STT. Cooldown padrão não foi alterado neste kit.
- Nenhum ajuste no repositório `home-ROSIE-manipulation` ou de outros responsáveis. Conclusões dependentes do microfone oficial continuam pendentes.
- Após aplicar, registrar testes ROS 2/Whisper, commit novo e status nos checkpoints. Não confundir kit aprovado localmente com NUC aprovado.


## Atualização — 08/11/2026

Para o estado mais recente do desenvolvimento, decisões, dependências, testes e pendências, consultar [ROSIE_04_TRANSFERENCIA_CONTEXTO_2026-11-08.md](ROSIE_04_TRANSFERENCIA_CONTEXTO_2026-11-08.md). Informações históricas de estado neste documento não substituem o checkpoint mais recente.


## Configuracao oficial da equipe - 08/11/2026

- ROS 2: Humble.
- ROS_DOMAIN_ID: 10.
- ROS_LOCALHOST_ONLY: 0 para comunicacao com outros computadores.
- Qwen3: 127.0.0.1:8080.
- Whisper: 127.0.0.1:8091.
- Dependencias externas: external/.
- Silero: external/rosie-vad/.
- TTS: external/rosie-tts/.
- Os modelos e executaveis externos nao sao versionados no Git.
- Antes de remover atalhos legados da Home, verificar as referencias no codigo.
- As etapas e decisoes anteriores permanecem preservadas.
