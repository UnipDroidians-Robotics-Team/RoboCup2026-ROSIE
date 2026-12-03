# ROSIE — Registro de decisões e arquitetura

> Atualização de 19/11/2026 — Navigation and Follow Me: a configuração de WP3/TF
> mencionada neste histórico foi substituída pela parada indicada pelo operador,
> seguida de confirmação terminal da Action. Os pontos cadastrados agora são
> entrada, WP1, WP2 e saída. Consulte o fluxo vigente em
> [ROSIE_FLUXOS_REGULAMENTO.md](ROSIE_FLUXOS_REGULAMENTO.md#navigation-and-follow-me--páginas-3840).

> Fonte de verdade humana para não perder decisões no limite de mensagens. Atualizar sempre que houver mudança de decisão. Última revisão: **06/11/2026**.

## A. Organização do desenvolvimento

1. **Foco da equipe:** Salomão desenvolve somente Interaction; Ricardo Visão/Navegação; João Manipulação. Verificar contratos antes de alterar integração; evitar editar diretamente módulos de outros responsáveis.
2. **Branch/PR:** desenvolvimento em `feature/interaction-intents`; checkpoints em commits pequenos com `git diff --check`, testes e status limpo. Fazer PR para `main` **após revisão final**, não ao término de cada etapa. Privacidade do repositório precisa ser respeitada.
3. **Prioridade por prazo:** produzir a maior parte possível sem testes práticos, mantendo simulações fortes. O teste físico de navegação/manipulação não pode ser considerado concluído por suíte mockada.
4. **Arquivos para continuidade:** pedir/usar ZIP do repositório mais recente quando retomar um chat, comparar `HEAD`, confirmar contratos e não reconstruir sobre código antigo.
5. **Sem mudanças prematuras de cronograma:** a face fica **por último**. Revisão PDFs e Verbal Interaction permanecem prioritárias depois da conclusão dos procedimentos.

## B. Organização das cinco provas

1. Launch independente por prova: `personal_recognition`, `navigation_follow`, `object_manipulation`, `restaurant`, `verbal_interaction`. Seleção por voz ou Service ROS 2; botão físico opcional/pendente de validação.
2. Provas **não executam em fila**; uma tarefa por vez, com exclusividade e cancelamento global. A Interaction/TTS/STT continuam operando durante a prova (conforme estado apropriado), não são desativados pelo launch.
3. Uma Action só está concluída quando chegar seu **resultado terminal**; rejeição, falha, timeout, cancelamento e entregas parciais devem ser propagados. Feedback é andamento, não sucesso.
4. ROSIE confirma ordens e informa início/andamento/fim/falha verbalmente. Implementação em inglês para os diálogos de prova.

## C. Voz / comportamento

1. Wake Word para chamadas espontâneas; **sem Wake Word** quando a ROSIE acabou de perguntar algo e espera resposta contextual.
2. A escuta contextual abre **depois de terminado o TTS**, não enquanto a ROSIE está falando; voltar ao estado fechado quando houver cancelamento, timeout ou mudança de fase.
3. STT deve aceitar resposta mais longa e encerrar por silêncio contínuo (exemplo discutido: até ~10 s de fala, ~3 s de silêncio). **Esses valores eram estimativas**, a configuração real depende dos testes no microfone oficial.
4. Whisper tiny foi usado, possível substituição/otimização será analisada quando o microfone oficial estiver disponível. Evitar desviar de prioridade antes disso.
5. Cumprimentos naturais (como “Hi Rosie, how are you?”) têm reconhecimento determinístico sem depender do Qwen3.
6. Qwen3 atende NLU/perguntas gerais; diálogo do Restaurant usa **cardápio configurado e parser conservador**, não inventa produtos.

## D. Restaurant — sequência decidida

1. ROSIE inicia a prova já no balcão. Registrar **pose atual no mapa como `bar`** via TF+`AddLocation` e confirmar sucesso. **Não pedir posição ao barman no início.**
2. `ApproachRaisedHand` detecta mão levantada e realiza aproximação; aguardar resultado final. Registrar pessoa/track temporário.
3. Ao chegar, ler **nova pose** TF e cadastrar localização temporária `restaurant_table_N` no mapa; não confundir a pose do robô com centro geométrico da mesa ou XYZ da câmera. Só falar de pedido depois que o Service confirmar a mesa.
4. Perguntar pedido sem Wake Word, reconhecer de **1 a 3 itens** do menu, repetir o pedido e aceitar `yes/no` e correções. Registrar quantidade, nomes e mesa.
5. Após confirmação e TTS finalizado, navegar para `bar`, aguardar `NavigateToLocation.Result`, anunciar verbalmente os itens ao barman. **Falar ao barman não comprova que ele ouviu/entendeu**.
6. **Próximo:** coletar os produtos, preferencialmente reutilizando as Actions de Manipulação já publicadas. Testar comportamento de `PickAndPlaceMany`, classes/quantidades, retorno final e segurança.
7. Depois: voltar à mesa cadastrada, entregar, confirmar resultados, registrar falhas/parciais e completar relatórios. Ambição: realizar sem penalizações, dentro dos limites de hardware e regras.
8. Para rotular objetos: Visão publica `name`, `category`, `object_id` textual, `track_id`; não equiparar o `object_id` textual ao identificador usado pelo João. Classe e disponibilidade precisam ser confirmadas antes de ativar braço.
9. Integração física via ROS 2 entre hardwares, **sem fios dedicados extras**. ROS 2, interfaces e tópicos existentes devem ser reutilizados.

## E. Outras provas

- **Navigation and Follow Me:** WP1/WP2, registro de operador, acompanhamento, parada a pedido, verificação WP3 usando pose no mapa/TF, saída e retorno integrados por código. Detecção de porta aberta está incerta e **início temporário manual/voz/botão é aceitável**, mesmo com possível desconto; Ricardo é responsável pelo detector.
- **Personal Recognition:** pequena pausa no início, detectar pessoa visível próxima, “Hi, I'm Rosie, what's your name?”, cadastrar via `RegisterPerson`, aguardar TTS e pausa de 60 s, giro de 180° necessário via Action/Service ainda pendente com Ricardo, reidentificar via tópico `/rosie/vision/persons`, contar pessoas e gerar evidência. Usar `identified=true`, `person_id`, `name`, `track_id`; confirmar condições reais e evitar afirmar giro implementado.
- **Object Recognition and Manipulation:** Vision fornece identificações e JPEG anotado; Manipulação fornece Actions e resultados. `PickAndPlaceMany` integrado com **guarda de classes** e transferência automática desativada por padrão até a configuração/validação real.
- **Verbal Interaction:** usar a Interaction existente, **não outra máquina de estados grande sem necessidade**. Controlar seis perguntas, tempo de resposta e registros específicos.

## F. Evidências, PDFs e logs

1. Visão e Interaction rodam em hardwares diferentes. Transferência de imagens **pelo Service ROS 2**, não por pasta compartilhada.
2. Contrato `/rosie/interaction/submit_evidence` foi testado com JPEG anotado; metadados incluem identificações e bounding boxes. `/rosie/interaction/export_reports` exporta PDFs; há SQLite de eventos.
3. Foram gerados **PDFs reais** de Personal/Object, com imagens. A funcionalidade de transmissão está validada, mas os PDFs **não são definitivos para a pontuação**.
4. Pendências: remover duplicações de objetos/pessoas, associar por prova/instância, classificar conforme categoria **oficial** da competição, evidência de multidão com bounding boxes/contagem, completar relatórios do Restaurant e demais procedimentos.
5. Reconhecimento de rótulos incorretos e falsos positivos permanece responsabilidade primária da Visão; relatórios devem registrar apenas resultados validados e não inventar dados.

## G. Face da ROSIE — somente no final

- Hardware dedicado: **Raspberry Pi**, tela própria. Sem dependência de internet, sem WebView; janela Python/Pygame preferida e nó ROS 2 próprio se necessário.
- Estados reativos: `idle`, ouvindo, pensando, falando, erro, feliz/confirmação, atenção/alerta.
- Receber estados/eventos de Interaction, TTS/STT e procedimento. **Único comando direcional explícito** previsto: direção do olhar durante o Restaurant. Não dar à face controle do procedimento.
- Verificar o código preexistente no backup original `ROSIE.zip`/pacote `rosie_face`, mas não antecipar implementação.

## H. Dependências e incertezas (não transformar em “concluído”)

- Ricardo: comando/Action/Service de **giro 180°** ainda pendente; porta aberta do Navigation/Follow Me carece validação; reidentificação e stream de pessoas/objetos estão disponíveis segundo integração.
- João: Actions disponíveis, validação conjunta de Manipulação física pendente; não solicitar nova funcionalidade já entregue sem motivo.
- Microfone oficial não disponível no último checkpoint; STT inconstante, aguardando instrumentação.
- Service `AddLocation`: endereço `/rosie/maps/add_location` e `source="manual"` para coordenadas de TF fornecidas pelo Interaction, alinhados ao Map Manager. Falta validação da comunicação na ROSIE real.
- Nenhum procedimento completo está confirmado fisicamente até o último checkpoint.

## Histórico de mudanças de decisão (acrescentar abaixo)

| Data | Decisão | Razão | Consequência |
|---|---|---|---|
| 2026-11-05 | Não usar pasta compartilhada para imagens | Visão e Interaction em computadores separados | Service ROS 2 SubmitEvidence, validado na prática |
| 2026-11-05 | Registrar posição inicial como `bar` | Prova começa no balcão | TF e AddLocation antes de ApproachRaisedHand |
| 2026-11-05 | Usar Wake Word contextual | Diálogo natural nas provas | Escutar depois de TTS; não exigir Wake Word em respostas |
| 2026-11-06 | Continuar Restaurant pela coleta após retorno ao bar | Stage5 terminou retorno e anúncio | Próxima implementação Stage6; sem alegar entrega pronta |

> **Regra de manutenção:** se uma decisão for alterada, registre data, decisão anterior, nova decisão e motivação; não apenas apague o histórico.
