# Validação

Este arquivo reúne resultados históricos herdados de `rosie_perception`.
Referências antigas a comandos por tópico não se aplicam ao `rosie_perception`
atual, que recebe comandos somente por actions e serviços. Consulte o
[README atual](../README.md) para as interfaces disponíveis.

## Limpeza com profundidade compacta e margem remembered — 23/10/2026

- A remoção por espaço livre usa janelas ajustadas ao voxel de 4 cm da nuvem
  de navegação, com medição válida nas cinco regiões e ao menos cinco pontos
  distintos no conjunto. Três observações consecutivas confirmam a limpeza.
  Profundidade ausente, oclusão, borda da imagem e caixa sobre a posição continuam
  impedindo a remoção; simplesmente estar no campo de visão não prova ausência.
- Objetos `remembered` recebem mais 10 cm de raio ocupado, limitado a 1,5 m
  no total. Snapshot e marcador usam o mesmo raio; ao serem detectados novamente,
  retornam ao raio observado. A margem não acumula nem altera a retenção de 2 m.
- 20 testes unitários passaram. O probe ROS isolado (domínio 89, localhost)
  passou com profundidade reduzida por voxel, margem temporária, marcador,
  redetecção, oclusão, interrupção de imagens, limpeza, reset e limite de 2 m
  com TF ausente/antigo. Nenhum comando de movimento foi enviado.
- Compilação de `rosie_map_manager` e `launch_rosie` concluída. Configuração
  instalada conferida com o fonte; hashes de 50 arquivos de percepção e descrição
  preservados. Tracking, seguimento, URDF e filtros dos sensores não mudaram.
  Atualizar esses dois pacotes no NUC e reiniciar; Pandora não precisa de mudança.
- Ainda é necessário repetir o teste físico da cadeira: a margem adicional
  não mede partes ocultas nem comprova que todos os pés ficaram protegidos.

## Limite de distância para objetos remembered — 23/10/2026

- Objetos confirmados no estado publicado `remembered` são removidos quando
  seu centro fica a mais de 2 m da base no plano XY. Objetos visíveis e objetos
  lembrados exatamente no limite ou dentro dele permanecem. O raio/tamanho
  estimado do objeto não amplia a distância de retenção.
- A checagem ocorre na publicação a 5 Hz, inclusive sem novas imagens, e usa
  TF recente `odom -> base_footprint`. TF ausente, inválido ou antigo impede
  essa remoção até haver posição válida. O snapshot e os marcadores são gerados
  depois da remoção, usando o mecanismo existente de limpeza do costmap.
- Parâmetros adicionados em `semantic_objects.yaml`: `remembered_radius: 2.0`,
  `base_frame: base_footprint` e `robot_tf_max_age: 1.0`. Uma nova observação após
  a remoção precisa confirmar o objeto novamente; não restaura o registro apagado.
- 17 testes unitários passaram, incluindo quatro novos para borda de 2 m,
  posição horizontal, visibilidade/idade das observações, deslocamento sem
  frames novos e recusa de posição inválida. O probe ROS passou com confirmação,
  oclusão, interrupção da câmera, remoção por profundidade, TF ausente/antigo e
  deslocamento simulado da base. Sem motores ou validação física nesta execução.
- Compilação de `rosie_map_manager` e `launch_rosie` concluída. Percepção,
  tracking, seguimento e URDF/calibração preservados. Interfaces da action e
  algoritmos de navegação/costmap não mudaram. Atualizar esses dois pacotes no
  NUC, compilar e reiniciar a navegação; não é necessário atualizar a percepção.
- A regra limita memória distante; não corrige identificação falsa como notebook
  nem reduz áreas estimadas incorretamente enquanto o objeto permanece visível
  ou lembrado dentro de 2 m. Não constitui medição de espaço livre.

## Objetos semânticos e aproximação — 22/10/2026

- STVL da RealSense passou de 6 para 3 s nos costmaps local/global dos dois
  perfis. LiDAR, footprint, inflação existente e parâmetros de movimento
  permaneceram iguais à versão após a reversão.
- Novas mensagens `MappedObject`/`ObjectMap` e action `NavigateToObject` em
  `rosie_map_interfaces`. Nós `object_memory`/`object_navigator` em
  `rosie_map_manager`, iniciados pelos launches de navegação no NUC.
- A memória lê somente saídas existentes da visão/profundidade. Pessoas são
  excluídas; são exigidas três observações para confirmar e quatro com evidência
  de fundo para remover. Posição lembrada fora da visão permanece na sessão.
  O raio é uma estimativa da extensão horizontal observada, com margem, não
  uma reconstrução completa do objeto ou garantia de tamanho físico.
- `SemanticObjectLayer` recebe snapshots completos e projeta discos ocupados
  antes da inflação. A atualização/remoção limpa a contribuição anterior;
  sensor bruto não renova registros semânticos nem os apaga. Não modifica `/map`.
- A action aceita ID ou posição explícita, procura uma aproximação livre fora
  do objeto, verifica footprint/rota e delega ao Nav2. Retorna feedback/resultado
  e encaminha cancelamento apenas aos goals que criou. Rejeita seleção de pessoa
  ativa, inclusive espera por reconhecimento. Código do seguidor não alterado.
- **13 testes unitários novos passaram**: confirmação, ruído isolado, perda,
  oclusão, ambiguidade, timestamps, limite/session reset, geometria, profundidade
  medida, footprint e rejeição de rotas atravessando o alvo.
- **155 testes de percepção e 1 teste de launch passaram**. Na percepção,
  somente a expectativa de expiração no teste de configuração foi atualizada
  de 6 para 3 s; scripts/configuração/launches e URDF preservados byte a byte.
- `probe_object_memory_ros.py` passou com o nó real e metadados/nuvem/TF
  sintéticos: confirmação, retenção com oclusão/câmera parada, remoção por
  profundidade e limpeza explícita com troca de sessão.
- `probe_semantic_costmap_ros.py` passou com costmaps reais em `odom` móvel
  e `map`: disco, inflação, mudança/remoção, manutenção da camada estática,
  perda do publicador e reprojeção após alteração de `map -> odom`. O teste
  carrega a nova camada, estática e inflação; não requer o STVL ausente na Pandora.
- `probe_object_navigation_ros.py` passou com a action real e Nav2 simulado:
  ID/posição, afastamento, feedback, sucesso/falha, cancelamento inclusive antes
  da aceitação Nav2, timeout, concorrência, seleção de pessoa, remoção/movimento
  do objeto, candidatos ocupados e costmap antigo.
- Todos os probes usam ROS_DOMAIN_ID=89/localhost, com sockets autorizados fora
  do sandbox, sem drivers, controller, serial ou movimento físico. Não houve
  teste com YOLO ao vivo, medição de latência/carga no NUC ou validação física
  da geometria. A serialização de clientes externos simultâneos ainda cabe ao
  sistema de tarefas: observação de status não é arbitragem atômica global.
- Para ativar, sincronizar e compilar `rosie_map_interfaces`, `rosie_map_manager`
  e `launch_rosie` no NUC e reiniciar a navegação. Pandora/percepção não exige
  mudança. Instruções, interfaces, cancelamento e opção de desativação em
  [`launch_rosie/README.md`](../../launch_rosie/README.md).

## Reversão da memória de obstáculos — 22/10/2026

- Reversão autorizada após o operador relatar aumento acentuado de pontos
  no teste físico. A retenção sem expiração em um raio de 2 m também podia
  conservar ruído; os testes sintéticos anteriores não validaram esse cenário.
- Restauradas as configurações anteriores: RealSense com STVL e expiração
  de 6 s nos dois perfis; LiDAR global de mapeamento com STVL de 3 s e camada
  separada de espaço livre. LiDAR local, controllers e velocidades preservados.
- Removidos `ObservedDepthLayer`, sua memória C++ e o teste específico.
  Dependência STVL e manifesto de plugins restaurados. O probe anterior foi
  restaurado; o teste de configuração acompanha STVL sem reintroduzir as
  expectativas obsoletas de `z_voxels`.
- URDF/calibração, tracking, reconhecimento, seleção e seguimento não alterados.
- Compilação de `launch_rosie` concluída. Passaram os seis testes de profundidade/
  configuração e o teste do launch. Comparação confirmou os parâmetros idênticos
  aos anteriores e os arquivos de percepção/descrição preservados byte a byte.
- Sem execução física ou integração STVL nesta reversão: o plugin não está
  instalado nesta Pandora. O NUC deve manter a dependência usada anteriormente.
  Sincronizar `src/launch_rosie`, recompilar e reiniciar o launch no NUC.
- O registro abaixo descreve a implementação retirada, não o estado atual.
  Os resultados sintéticos não constituem validação física desta reversão.

## Memória e limpeza de obstáculos — 22/10/2026

- Nova `launch_rosie/ObservedDepthLayer` nos costmaps local/global dos dois
  perfis. Mantém obstáculos de profundidade até 2 m da base sem expiração
  por ausência de visão; remove após três observações novas consecutivas de
  espaço livre por raios 3-D medidos. Oclusão e pixels inválidos não limpam.
  Fora de 2 m, a memória expira após 6 s; acima de 6 m, é descartada.
- Memória em `odom`, reprojeção no frame do costmap e independência do LiDAR.
  Recuperação genérica do Nav2 preserva a memória próxima; falta de nuvem/TF
  recente deixa a camada desatualizada. Um reinício do processo perde a memória.
- No perfil de mapeamento, o LiDAR global passou a usar a mesma camada temporal
  do local, com raios de limpeza e expiração de 3 s na própria camada. O LiDAR
  do perfil de mapa salvo e o `/map` do SLAM não foram alterados.
- Comparação dos fontes com a cópia anterior confirmou que scripts, configuração
  e launches de percepção, tracking, identidade e seguimento ficaram intactos.
  Na percepção, apenas testes e este registro foram atualizados. Os parâmetros
  de controllers/velocidades e o URDF não foram editados.
- Compilação de `launch_rosie` concluída; teste C++ `depth_memory` passou pelo
  CTest/ament. Cobre ponto cego, confirmação, oclusão, mesas, dados inválidos,
  timestamps repetidos, expiração distante, footprint e capacidade da memória.
- Suíte de percepção: **155 testes passaram**, incluindo tracking/seguimento.
  O teste obsoleto de configuração `z_voxels` agora verifica a camada realmente
  utilizada. O teste Python do launch também passou.
- `probe_depth_costmap_ros.py` passou nos **quatro cenários**: local/global ×
  mapa salvo/mapeamento. Usou plugins Nav2 e nó de profundidade reais, com
  sensores, TF e mapa sintéticos. Verificou retenção por mais de 6 s, recuperação
  sem apagar a memória próxima, oclusão, limpeza por espaço livre, independência
  do LiDAR, saúde da câmera e dados inválidos. Os cenários globais também
  verificaram a reprojeção após correção de `map -> odom`.
- Repetição focada no global de mapeamento confirmou remoção de marcas LiDAR
  por raios livres em menos de 1,5 s (antes da expiração de 3 s), e ausência
  da projeção letal antiga após deslocar `map -> odom` em 0,5 m.
- Os probes usam domínio ROS 89 e localhost, com permissão para sockets fora
  do sandbox. Frequências de atualização/publicação do costmap foram elevadas
  para 10 Hz somente no teste. Não medem latência ou carga da CPU real do NUC.
  Nenhuma câmera física, controller, ponte serial ou movimento foi iniciado.
- É necessário sincronizar `src/launch_rosie`, compilar no NUC e reiniciar o
  bringup para ativar. Validar fisicamente observação/remoção de cadeira e
  aproximação antes de avaliar em navegação. Um objeto removido no ponto cego
  pode manter a passagem bloqueada até a região ser observada novamente.
  Marcadores semânticos do YOLO continuam como uma entrega separada.

## Diagnóstico da inclinação da câmera — 22/10/2026

- Novo `calibrate_camera_tilt.py`: seleção de chão no RGB por janela Tk,
  profundidade alinhada com correção de distorção, ajuste robusto de plano e
  estimativa de roll/pitch usando apenas o TF interno da câmera. Não altera
  URDF, altura, configuração da câmera ou seguimento e não comanda movimento.
- 13 testes novos passaram: sinais de pitch/roll, alturas e yaw distintos,
  transformação interna fornecida, outliers, paredes/teto, área estreita,
  dados inválidos, unidades, distorção e estabilidade entre medições.
- `probe_camera_tilt_ros.py` passou no domínio 89/localhost, fora do sandbox
  devido ao bloqueio de sockets. Recuperou pitch de -8° a partir de imagens
  alinhadas sintéticas, mesmo com TF de montagem propositalmente em +30° e
  altura de 99 m. Rejeitou imagem repetida, antiga e sem sincronização RGB.
- Suíte completa: 155 testes, 154 passaram. Permanece o erro anterior de
  `z_voxels` no teste de configuração do Nav2, sem alteração dessa configuração.
- Compilação de `rosie_perception` concluída. Nenhuma dependência foi instalada.
  A seleção gráfica e a exatidão com a RealSense física ainda precisam de
  validação pelo operador; nenhum ângulo real da Rosie foi medido nesta execução.

## Contagem de pessoas — 22/10/2026

- Novo serviço `rosie_vision_interfaces/srv/CountPeople`, tópico JSON
  `/rosie/vision/people_count` e comando `contar pessoas`. Contam detecções
  atuais após a combinação dos modelos, incluindo pessoas sem ID, rosto ou
  profundidade. Tracks retidos sem detecção não entram na contagem.
- Sem imagem válida/recente, retorna `success=false` e contagens `-1`.
  Uma imagem válida vazia retorna zero. O limite padrão de idade é 2 s,
  considerando timestamp de captura e tempo desde a recepção, inclusive inferência.
- 11 testes novos passaram. Suíte completa: 142 testes, 141 passaram, sem
  ignorados. Permanece o erro anterior de `z_voxels` no teste de configuração
  do Nav2, documentado abaixo; nenhuma configuração de navegação foi alterada.
- `probe_people_count_ros.py` passou com a `.venv`, domínio 89 e localhost:
  callback real da imagem com detector sintético, serviço/tópico/comando ROS,
  pessoas desconhecidas e sem ID/profundidade, nome mantido, exclusão de objetos
  e tracks ausentes, zero pessoas, câmera interrompida e recuperação.
  O teste foi executado fora do sandbox devido ao bloqueio de sockets locais.
  O Python do sistema apresentou incompatibilidade NumPy 2/cv_bridge; o ambiente
  `.venv` existente, compatível, foi usado sem alterar dependências.
- Compilação de `rosie_vision_interfaces` e `rosie_perception` concluída; executável
  instalado conferido com o fonte. Sem câmera real ou movimento físico.
  Reinicie a percepção e valide a contagem com pessoas presentes/ausentes,
  de costas e desconhecidas. A contagem por imagem pode oscilar com falhas
  momentâneas do detector; não é um contador acumulado de visitantes.

## Continuidade do alvo — 22/10/2026

- Reprodução anterior: após uma imagem sem detecção, o ByteTrack não retomava
  uma pessoa que reaparecia com confiança 0,15. Agora uma associação isolada
  com IoU >= 0,60 pode reativar o mesmo ID em até 45 frames e 3 s. Não cria
  detecções previstas, não transfere nomes e não aumenta a confiança publicada.
- Reprodução anterior: um salto isolado de profundidade de 2,0 para 2,8 m
  invalidava permanentemente uma identidade, mesmo mantendo o ID e a caixa.
  Para uma identidade confiável continuamente observada, a medição é retida
  sem perder o alvo. A posição retoma com profundidade compatível ou três
  medições consistentes do novo nível. Cadastro mantém suas verificações.
- A ausência breve usa 45 frames/3 s, sempre condicionada à geometria e à
  ausência de conflito. Nome, ID explícito e seleção automática podem retomar
  uma continuidade validada no mesmo ID sem exigir outra observação facial.
  Cruzamento, perda prolongada ou rosto conflitante continuam bloqueando.
- `.venv/bin/python -B -m unittest discover -s src/rosie_perception/test -q`:
  131 testes executados, 130 passaram, sem testes ignorados. O único erro foi
  `test_nav2_layers_cover_camera_and_keep_floor_only_for_clearing`, que espera
  `z_voxels` de uma configuração anterior ao STVL. O erro foi reproduzido
  usando a cópia dos testes anterior a esta alteração; não foi modificado.
- `probe_named_navigation_ros.py` passou em domínio 89, somente localhost,
  com Nav2 simulado: retorno do mesmo ID sem rosto, profundidade rejeitada
  preservando seleção, cruzamento exigindo confirmação, troca para novo ID
  reconhecido e StopFollowing cancelando. A checagem de TF ausente do teste
  passou a solicitar um frame inexistente, sem depender de `clear()` apagar
  transformações estáticas.
- `colcon build --packages-select rosie_perception --symlink-install` passou.
  Executáveis instalados conferidos contra os fontes atualizados. Modelos,
  limiares faciais e arquivos de pessoas cadastradas não foram alterados.
- Sem execução da câmera ou movimento físico. Reiniciar a percepção para
  carregar as mudanças; a estabilidade em cenas reais ainda precisa ser medida.

## Correção — recuperação após falha do Nav2

- Identificada por leitura do código uma falha permanente no seguidor:
  abort/rejeição preenchia `fault`; `update()` ignorava posições posteriores,
  enquanto o marcador da pessoa continuava sendo publicado por outro caminho.
  Os avisos enviados pelo usuário indicam ausência de profundidade, mas não
  comprovam por si só qual resultado o Nav2 retornou naquela execução.
- Seguimento agora agenda nova tentativa com intervalo de 2 s, aceita novas
  posições e pode reenviar o mesmo destino se ele falhou. Na ausência da pessoa,
  conserva o destino enviado. Parada/seleção nova limpam a repetição; cancelamento
  do servidor não inicia repetição, e aproximação finita mantém falha terminal.
- Aviso de posição inválida agora explica que a seleção permanece ativa.
- Sem novos testes ou execução do robô, conforme pedido do usuário.
  A recuperação com Nav2/câmera reais ainda precisa ser validada em uso.

## Remoção do atalho antigo — 20/10/2026

- Removido `target_navigation.launch.py`, inclusive da instalação, seu teste
  específico e os resíduos de build/install do pacote já apagado pelo usuário.
- Preservado o cliente Nav2 `rosie_perception/rosie_perception/target_navigation.py`,
  importado pelo seguidor de pessoas; ele não é o pacote removido.
- Nenhum teste novo executado nesta remoção, conforme solicitado.
  As contagens abaixo descrevem a versão anterior, que ainda tinha o atalho.

## Atualização — 20/10/2026: RealSense nos costmaps do Nav2

- Escopo: `rosie_perception` e `launch_rosie`. Ambos compilados neste workspace;
  **119 testes de percepção e 2 testes de launch passaram**. Os testes de launch
  verificam a configuração efetiva com profundidade habilitada/desabilitada e
  a compatibilidade do launch antigo após remover o pacote de navegação próprio.
- `probe_depth_costmap_ros.py` passou com os plugins reais do Nav2 Humble,
  separadamente nos costmaps local e global. Imagens, LiDAR, mapa e TF simulados:
  mesa a 0,75 m e obstáculo a 1,35 m são marcados, o LiDAR não os apaga,
  medições do piso limpam sem marcar, interrupção da câmera preserva ocupação,
  imagens antigas/vazias ou calibração incompatível não geram nuvem válida.
  Domínio 89/localhost, sem controller, ponte serial ou movimento.
- O teste inicial via colcon de `launch_rosie` encontrou incompatibilidade entre
  o pytest do sistema e um plugin anyio do usuário. A execução unittest dos
  mesmos dois testes passou. Não foram alteradas dependências globais.
- O NUC ainda não estava executando os nós. Não houve validação física de
  câmera, tráfego Pandora–NUC, obstáculos ou velocidade nesta atualização.
  Limites de velocidade preservados; mapa salvo e localização continuam no LiDAR.
- Instruções de compilação, partida e parâmetros em
  [`launch_rosie/README.md`](../../launch_rosie/README.md).

Para repetir o teste de integração:

```bash
source /opt/ros/humble/setup.bash
source install/local_setup.bash
ROS_DOMAIN_ID=89 ROS_LOCALHOST_ONLY=1 ROS_LOG_DIR=/tmp/rosie_depth_costmap_logs \
  .venv/bin/python src/rosie_perception/test/probe_depth_costmap_ros.py
```

## Atualização — 20/10/2026: último destino e coordenadas dos olhos

- Alterações restritas a `src/rosie_perception`; compilação e instalação no
  workspace concluídas. **114 testes unitários passaram pelo colcon**, sem falhas.
- `probe_target_navigation_ros.py`: perda mantém o destino efetivamente enviado,
  mesmo com a base mudando de posição; chegada espera sem reenviar; retomada
  atualiza o destino; parada explícita cancela. Também verifica perda e parada
  durante aceitação pendente, preempção, resultados antigos e aproximação finita.
- `probe_named_navigation_ros.py`: serviços e tópicos ROS reais com pessoas,
  profundidade, TF e servidor Nav2 simulados. Caio no ID 72 perde a visão;
  último destino conclui; reconhecimento no ID 91 permite retomar.
  Mensagem inválida, identidade incerta, imagem antiga, falta de profundidade/TF
  e câmera parada preservam o destino. `StopFollowing` cancela e impede retomada.
  O tópico `/rosie/vision/eyes_target` acompanha a seleção/ID e sinaliza invalidez.
- `probe_hybrid_navigation_ros.py` e `probe_person_selection_ros.py` passaram,
  preservando alinhamento próximo via Nav2, histerese e modalidades de seleção.
  Todos os probes desta atualização usaram domínio ROS 89 e localhost; a execução
  inicial com sockets bloqueados foi repetida fora do sandbox.
- Novos testes unitários cobrem pixel/normalização/XYZ e distância do rosto,
  profundidade ausente, rejeição de dados inválidos, expiração com timestamp
  original, ausência/ambiguidade, troca de ID por nome e ausência de fallback
  para outra pessoa. A localização do rosto selecionado não consome embeddings
  durante confirmação/cooldown; funciona sem perfis e deixa oportunidades para
  reconhecimento das demais pessoas com o intervalo padrão.
- Não houve teste de câmera real nem movimento físico nesta atualização.
  A latência/acurácia da medição facial em uso real ainda não foi medida.
  Reinicie os nós da percepção para carregar os executáveis atualizados.

Para repetir os testes ROS, após carregar ROS e `install/setup.bash`:

```bash
ROS_DOMAIN_ID=89 ROS_LOCALHOST_ONLY=1 ROS_LOG_DIR=/tmp/rosie_last_goal_logs \
  .venv/bin/python src/rosie_perception/test/probe_target_navigation_ros.py
ROS_DOMAIN_ID=89 ROS_LOCALHOST_ONLY=1 ROS_LOG_DIR=/tmp/rosie_named_eyes_logs \
  .venv/bin/python src/rosie_perception/test/probe_named_navigation_ros.py
```

## Atualização — 19/10/2026: reconhecimento rápido, viradas e RegisterPerson

- Somente `src/rosie_perception` foi alterado. Pesos e cadastros preservados,
  incluindo o legado de Ricardo. Similaridade 0,60, margem 0,08 e duas
  confirmações continuam exigidas. O detector aceita rostos menores com maior
  confiança; o cadastro continua exigindo faces de ao menos 40 px.
- **103 testes passaram**, incluindo ByteTrack real com detecções simulando
  frente/lado/costas, caixa estreita, confiança baixa e ausência breve. Também
  cobrem manutenção do nome após face inconclusiva, confirmação de outro rosto,
  cruzamentos, seleção por ID/profundidade, coleta inicial sem perfil, timeout,
  conflito de nomes e conclusão de disco após mudança de trajetória.
- `smoke_registration_ros.py` passou em ROS_DOMAIN_ID=88/localhost. Uma requisição
  real `RegisterPerson(name='Test Person')`, sem ID, selecionou o track 7 entre
  duas pessoas sintéticas, coletou amostras, persistiu e emitiu `stage=saved`.
  O teste usou diretório temporário; não cadastrou ninguém da câmera.
- Benchmark CPU com `buffalo_s`, `OPENBLAS_NUM_THREADS=1`, entradas sintéticas,
  duas execuções de aquecimento e mediana de oito execuções: configuração ONNX
  original, 31,95 ms de detecção + 40,18 ms de embedding; duas threads sem espera
  ativa, 15,89 + 24,79 ms; quatro threads, 15,22 + 23,06 ms. Escolhidas duas threads
  para deixar capacidade para câmera/YOLO. Essa medição não avalia acurácia.
- Testes ao vivo em ROS_DOMAIN_ID=87/localhost usaram RealSense 1280×720,
  os dois YOLO na GPU e InsightFace na CPU. Ricardo voltou a ser identificado
  usando o cadastro existente (confirmações de 0,63 a 0,785 nas leituras).
  A última coleta teve 1.348 frames, 985 chamadas faciais, 110 embeddings válidos,
  583 frames com alguma identidade e mediana de processamento de 122,7 ms.
  Ambiente do probe: `OPENBLAS_NUM_THREADS=1`, sem seguidor/movimento do robô.
  Foram armazenadas somente métricas, sem imagens ou novos cadastros.
- O teste revelou que caixas de pessoas ao fundo bloqueavam o rosto da pessoa
  mais próxima. A associação passou a considerar regiões de cabeça; caixas
  largas por braços abertos são limitadas pela altura. Ricardo permaneceu no
  mesmo ID e com nome dos frames 241 a 729, incluindo intervalos sem nova face.
  Uma detecção pequena encostando na borda da região provocou perda no frame
  730. A correção final rejeita esse contato mínimo; a sequência medida foi
  adicionada como regressão e passou. O usuário confirmou que realizou a
  sequência de virar de costas e voltar de frente durante o teste.
- Leitura final de 30 s com a correção do contato mínimo: 194 frames, 160
  chamadas faciais, 20 embeddings válidos e mediana de 121,3 ms/frame. Ricardo
  foi confirmado com 0,770. A cena também teve novas detecções sobrepostas e o
  nome voltou a ser ocultado por ambiguidade geométrica; o mesmo ID foi mantido.
  A falta do rosto por si só não apaga mais o nome, mas sobreposições ambíguas
  continuam exigindo reconfirmação. Não foi estimada uma taxa geral de acertos
  ou trocas de ID; estas leituras não garantem reconhecimento em toda pose/cena.
- Uma tentativa inicial teve `Device or resource busy`/desconexão da câmera e
  foi encerrada. As coletas seguintes receberam imagens normalmente.

Para repetir o benchmark e o teste de serviço (domínio ROS isolado):

```bash
OPENBLAS_NUM_THREADS=1 .venv/bin/python src/rosie_perception/test/benchmark_faces.py
source /opt/ros/humble/setup.bash
source install/setup.bash
ROS_DOMAIN_ID=88 ROS_LOCALHOST_ONLY=1 ROS_LOG_DIR=/tmp/rosie_registration_test_logs \
  .venv/bin/python src/rosie_perception/test/smoke_registration_ros.py
```

## Correção — 19/10/2026: regressão no reconhecimento de cadastrados

- O teste novo reproduziu uma falha da alteração anterior: uma inferência facial
  de 1,2 s fazia a próxima observação contínua descartar a primeira confirmação.
  Outro teste reproduziu a perda de um nome já confirmado após processamento
  demorado. Ambos falharam antes da correção e passaram depois.
- A janela de ausência agora se aplica a detecções perdidas e a pausas reais na
  chegada de imagens. O tempo de processamento de uma pessoa continuamente
  observada não reinicia o reconhecimento.
- Restaurado o uso das caixas suavizadas pelo ByteTrack para rostos, profundidade
  e continuidade. O novo adaptador estava retornando caixas brutas do detector.
  O teste de oscilação da caixa também falhou antes e passou após a correção.
- **87 testes passaram** no ambiente `.venv`. O modelo facial, os limiares de
  reconhecimento e os cadastros existentes não foram alterados.
- Duas leituras da RealSense em domínio ROS 87 confirmaram carregamento dos
  cinco cadastros e funcionamento dos dois YOLOs e do InsightFace/CPU.
  No primeiro teste foram 175 frames com pessoas e apenas um embedding facial
  válido; no segundo, 214 frames com pessoas e nenhum embedding válido.
  As medidas do segundo mostraram rostos de aproximadamente 25–31 pixels de
  largura, recusados pelo `face_min_size=40` que já existia antes da refatoração.
  Não houve confirmação de Ricardo nessa cena. Essas leituras antecederam a
  restauração das caixas suavizadas. Nenhuma imagem foi gravada; apenas métricas.

## Atualização — 19/10/2026: dois modelos e continuidade

- Escopo de fontes: somente `src/rosie_perception`. Modelos e cadastros existentes
  preservados. `colcon build --base-paths src --packages-select rosie_perception`
  concluiu, usando `Python3_EXECUTABLE=/home/pandora/Rosie/.venv/bin/python`.
- Suíte: **83 testes passaram**, sem testes ignorados, também via `colcon test`.
  Os novos testes exercitam ByteTrack real com predições determinísticas:
  detecção a 0,15 mantém ID existente, não cria pessoa fraca, retorno de oclusão
  recupera ID, frames vazios envelhecem/expiram tracks, classes não trocam IDs,
  duplicações entre modelos são fundidas e o ID permanece ao trocar a fonte.
- Continuidade: identidade e seleção sobrevivem a ausência breve compatível;
  tempo real excedido, excesso de frames, salto, outro ocupante durante oclusão,
  novo ID e cruzamento continuam impedindo recuperação indevida. A seleção
  anônima só retoma quando a percepção verifica a continuidade.
- Pesos reais carregados: YOLO26L (80 classes COCO) e `~/Rosie/best.pt`
  (classe `monster`, ID global 80). Inferência conjunta passou em CPU e GPU/FP16,
  com `bus.jpg` distribuído no Ultralytics e a imagem local de teste
  `monster_0006_jpg.rf.cbb4c9a303188e62507fb2277ba8d77a.jpg`.
  Ambos produziram suas classes esperadas; a segunda imagem publicou `monster`
  do modelo adicional e `person`, `bottle`, `laptop` do principal.
- GPU: quatro chamadas após aquecimento levaram 0,099–0,147 s/frame, incluindo
  ambos os modelos e associação. Primeiro frame: 4,218 s; primeira chamada com
  outra dimensão: 0,449 s. Amostra curta em imagens estáticas, sem InsightFace,
  RealSense ou carga completa do robô; não é medição de FPS da câmera.
- `smoke_ros.py`: nó real com dois modelos, frame preto 640×480 em CPU,
  publicação local e serviço FindObject concluídos; sem detecções no frame preto.
  Repetido fora do sandbox por bloqueio de sockets DDS; repetição sem esses erros,
  domínio 87/localhost, 7,091 s no primeiro frame e RSS máximo 1.020.376 KiB.
- Fontes Python compilados em memória. A configuração foi conferida contra a
  API instalada Ultralytics 8.4.173 e a
  [documentação de tracking](https://docs.ultralytics.com/modes/track/).

Reprodução da inferência de imagens (após ativar `.venv`, na raiz do workspace):

```bash
python src/rosie_perception/test/probe_models.py \
  .venv/lib/python3.10/site-packages/ultralytics/assets/bus.jpg \
  test/images/monster_0006_jpg.rf.cbb4c9a303188e62507fb2277ba8d77a.jpg \
  --device 0 --expect person monster
```

Não houve teste de câmera ao vivo, reconhecimento de rostos reais ou movimento
físico. As regras de oclusão/cruzamento foram verificadas com trajetórias
controladas; ainda é preciso medir perdas e trocas de ID em gravações reais.
Registros abaixo descrevem versões anteriores, com seus parâmetros da época.

## Atualização — 17/10/2026: cruzamentos e limpeza

- Compilação: `PYTHONDONTWRITEBYTECODE=1 ./build_rosie.sh --packages-select rosie_perception` concluída.
- 69 testes unitários passaram no ambiente `.venv` e na execução registrada no
  colcon. Os cenários novos cobrem sobreposição parcial, cruzamento entre frames,
  perda de detecção, descarte de evidência facial parcial, nomes publicados após
  troca de IDs e pausa/retomada nos modos nome, ID e pessoa mais próxima.
- `probe_named_navigation_ros.py` passou com servidor Nav2 simulado no domínio
  ROS 89, localhost: alvo incerto cancela o goal, nome antigo com estado incerto
  não retoma, identificação válida retoma, perda cancela e novo ID reconhecido
  permite seguir por nome. StopFollowing continua impedindo retomada.
- A primeira execução ROS teve restrições de sockets no sandbox; foi repetida
  fora do sandbox, no mesmo domínio isolado, sem os erros de transporte.
- Fontes Python compilados em memória. YOLO26L e os limiares do detector/ByteTrack
  permanecem os mesmos. Não houve teste de câmera, GPU ou movimento físico nesta
  atualização; as trajetórias e respostas faciais dos testes são simuladas.
- Limpeza: modelo OSNet inativo (9.336.983 bytes), caches e imports sem uso
  removidos. Utilitários Roboflow movidos de `scripts/` para `tools/`, preservando
  conteúdo e atualizando instruções. Testes, probes, módulos usados e cadastros
  de pessoas foram preservados. O CMake exclui caches da instalação de launch/config.

Para repetir a suíte sem varrer diretórios externos aos pacotes ROS:

```bash
source /opt/ros/humble/setup.bash
source install/setup.bash
PYTHONDONTWRITEBYTECODE=1 colcon test --base-paths src --packages-select rosie_perception
colcon test-result --test-result-base build/rosie_perception --verbose
```

Os registros abaixo descrevem as validações anteriores e suas limitações na época.

## Executado

- Compilação colcon: rosie_vision_interfaces, rosie_map_interfaces, rosie_perception,
  rosie_map_manager e rosie_ai_agent — cinco pacotes concluídos.
- 18 testes de percepção via unittest: passaram. Incluem módulos reais e modelos
  simulados para regras de reconhecimento, qualidade, limite, recusa do lock,
  retry, resultado antigo, continuidade/ambiguidade, objetos multiclasse com uma
  chamada YOLO, profundidade ausente e persistência após recriar o registro.
- Testes registrados em ament_cmake_test/colcon: comando unittest sem depender de
  pytest. O resumo colcon agrega a suíte em um caso; não são somente dois unitários.
- Compileall dos fontes Python: passou.
- LaunchDescription construída: seis entidades. Não equivale a iniciar o driver.
- Importação dos nove serviços gerados nos dois pacotes: passou.
- Suíte existente rosie_ai_agent: 11 passaram, um teste opt-in de navegação pulado.
  Os testes de despacho usam stubs; não comprovam transporte entre processos.
- Smoke real: nó criado, YOLO26L carregado, ByteTrack configurado, um frame preto
  640x480 processado em CPU, publicação local concluída e FindObject respondeu
  found=false. Nenhuma detecção no frame preto. Serviços locais disponíveis.
- Último smoke: 4.665 s para primeiro frame (inclui aquecimento); RSS máximo
  950056 KiB para processo completo. Não é benchmark de regime, nem de GPU.

## Condições e limitações

Python do sistema: falta Ultralytics e NumPy 2.2.6 conflita com cv_bridge.
Ambiente existente ~/Rosie/.venv: Ultralytics 8.4.173, InsightFace 2.1,
NumPy 1.26.4 e cv_bridge importáveis; conversão bgr8 confirmada. Os modelos
buffalo_s estão no cache local. A rede facial real não foi validada com fotografias
pessoais; os testes de qualidade usam detector/reconhecedor simulados.

O sandbox impede acesso normal à GPU/USB e sockets DDS. O smoke foi em CPU,
com warnings de transport UDP e CUDA; disponibilidade no grafo local não demonstra
comunicação com outros processos.

O usuário ligou a RealSense e depois iniciou o driver informando publicação em
/camera/camera/color/image_raw. Tentativa rs-enumerate-devices falhou com
`could not initialize udev monitor`; dispositivos /dev/video e USB não estavam
visíveis. Tentativa de echo via ROS falhou com PermissionError ao abrir socket.
Foi tentado novamente após o usuário informar mudança de permissão; ver resultado
complementar: a nova tentativa sem daemon também falhou ao criar socket UDP
(Operation not permitted) e terminou após 8 segundos sem receber um frame. O tópico configurado foi mantido independentemente do acesso.

Não foram realizados: reconhecimento de pessoas reais, tracking ByteTrack em
cruzamentos/oclusões reais, recepção RealSense alinhada, benchmark antes/depois,
transporte entre processos, transformação para map/base_link ou navegação real.
Não há alegação de redução medida de ID switches; as correções são conservadoras
e testadas em cenários unitários.

## Validar no terminal da Pandora

Com o driver já iniciado, use o mesmo ROS_DOMAIN_ID/RMW_IMPLEMENTATION do driver:

```bash
cd /home/pandora/Rosie
source /opt/ros/humble/setup.bash
source .venv/bin/activate
source install_perception/setup.bash
ros2 topic echo /camera/camera/color/image_raw sensor_msgs/msg/Image --once --field header --qos-reliability best_effort
python src/rosie_perception/test/probe_realsense.py --seconds 30
ros2 launch rosie_perception perception.launch.py camera:=false model:=/home/pandora/Rosie/yolo26l.pt
```

O probe não carrega YOLO nem grava imagens. Verifica recebimento RGB, pares de
depth recentes com mesmas dimensões, distâncias válidas e intrínsecos. Inspecione
os frame_ids relatados. Para testar visão, apresente objetos de classes distintas;
confira persons/objects, FindObject, coordenadas e cadastro antes/depois de reiniciar.
Para cruzamentos, registre vídeo/rosbag consentido com ground truth e compare a
base anterior e esta versão usando os mesmos frames, configuração e hardware.
Meça IDs incorretos, tempo em estado incerto, recall, p50/p95 de latência, FPS e
memória após aquecimento. Ajuste limiares somente com esses dados.

## Correção adicional: reconhecimento parcial parado

Adicionado recognition_idle_timeout=3.0 s usando relógio monotônico. Um timer
descarta ciclos ativos parciais sem execução nova por três segundos, limpa
evidências/histórico e permite recomeçar em 1/4 sem sair da câmera. Identidades
confirmadas, inferências em andamento e cooldown de ciclos esgotados são preservados.
Três testes adicionais validam 3/4 → timeout → 0/4 → 1/4, renovação do prazo e
preservação dos demais estados. Suíte atual: 21 testes passando. A atualização foi
compilada na instalação efetivamente usada, ~/Rosie/install. Reiniciar o nó é necessário.
