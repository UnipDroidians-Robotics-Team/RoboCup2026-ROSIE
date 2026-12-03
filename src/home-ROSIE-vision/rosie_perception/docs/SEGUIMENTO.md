# Seleção e seguimento de pessoas

O launch de percepção também inicia `follow_person_node`, que seleciona um alvo
e publica sua posição usando TF. Com `navigation:=true`, envia goals ao Nav2;
com navegação desabilitada, pode executar o giro visual descrito abaixo.

```bash
ros2 service call /rosie/vision/follow_person rosie_vision_interfaces/srv/FollowPerson '{id: 7}'
ros2 service call /rosie/vision/follow_person rosie_vision_interfaces/srv/FollowPerson '{}'
ros2 topic echo /rosie/vision/selected_person_id
ros2 service call /rosie/vision/stop_following rosie_vision_interfaces/srv/StopFollowing '{}'
```

`FollowPerson` recebe `name` (texto vazio por padrão) e `id` (-1 por padrão).
Nome não vazio tem prioridade sobre id. Exemplos:

```bash
ros2 service call /rosie/vision/follow_person rosie_vision_interfaces/srv/FollowPerson "{name: 'Ricardo'}"
ros2 service call /rosie/vision/follow_person rosie_vision_interfaces/srv/FollowPerson '{id: 7}'
ros2 service call /rosie/vision/follow_person rosie_vision_interfaces/srv/FollowPerson '{}'
```

Por nome, aguarda uma única detecção com `identified=true` e nome correspondente
(ignora maiúsculas/minúsculas e espaços nas extremidades). Trava seu track_id e
verifica o nome em cada mensagem. Se o reconhecimento associar o mesmo nome a
outro ID, troca automaticamente o ID e reinicia a correção de giro. Candidatos
faciais ainda não confirmados não bastam. A identidade mantida pela percepção
entre observações de rosto (`identified=true`) continua sendo aceita.

Se a trajetória ou identidade estiver incerta, houver perda do alvo ou mais de uma
detecção desse nome, mantém o último ID no tópico para consulta e deixa o Nav2
concluir o último destino enviado, sem atualizar esse destino. Pausa o giro visual
direto e remove o marcador da pessoa. Um nome antigo em uma mensagem
marcada `uncertain` não autoriza novos destinos. A retomada por nome exige identificação
confiável ou recuperação explícita da continuidade no mesmo ID após uma ausência
breve. Em outro ID, continua exigindo confirmação facial.
Não usa um ID antigo atribuído a outra pessoa. O status de centralização mostra
`name`, `mode` e `waiting_for_identity`. A ausência do rosto por si só não obriga
pausa se a percepção continuar sustentando a identidade com `identified=true`.
A associação depende da qualidade do reconhecimento existente; não o substitui.

Sem nome e com id >= 0, trava esse ID (inclusive 0), mesmo fora de vista. Nesse
modo não troca automaticamente de ID. Sem nome e sem id, escolhe a menor
`distance_m` positiva e finita; empate usa o menor ID. Depois mantém esse ID,
mesmo que outra pessoa se aproxime. Se não houver distância válida, aguarda.
A seleção automática consulta o último frame recebido há no máximo um segundo.
Também nesses dois modos a ambiguidade/perda pausa as atualizações do destino,
preservando a navegação já enviada. Se o alvo tinha
nome confirmado, a retomada aceita a mesma identidade ou continuidade verificada
no ID selecionado; não há troca automática de ID nesses modos. Uma ausência breve pode retomar no mesmo ID quando a percepção
publica `tracking_reacquired=true` com trajetória confiável. Após perda longa ou
ambiguidade, é necessária uma nova solicitação de seleção após a geometria estabilizar. Uma seleção explícita por ID
pode aceitar essa trajetória anônima estável, sem recuperar o nome antigo.
O status de centralização informa `requires_new_selection` nesse caso.
O campo `selection_reason` informa por que a seleção está aguardando; os campos
`tracking_reason`, `identity_reason` e `depth_status` em `/rosie/vision/persons`
permitem distinguir perda do corpo, ambiguidade e falta de distância. Uma falha
breve de profundidade mantém o alvo selecionado, mas não publica posição falsa.

Essas proteções não impedem toda troca interna do ByteTrack: uma troca sem sinais
geométricos observáveis ainda depende da revalidação facial. Podem ocorrer pausas
adicionais em oclusões. Validar disponibilidade e identificação em cruzamentos reais
antes de atribuir uma redução medida de trocas a esta alteração.

O tópico `/rosie/vision/selected_person_id` usa `std_msgs/Int32`, publica nas
mudanças e a 1 Hz, com QoS transient local. -1 indica nenhum ID selecionado.
A resposta do serviço também retorna `selected_id`. StopFollowing limpa ID,
nome e espera pendente. IDs menores que -1 são rejeitados sem alterar a seleção.

Após recompilar `rosie_perception`, carregue `install/setup.bash` em um terminal
novo e reinicie a percepção. As três formas de seleção usam o mesmo serviço
FollowPerson já existente; esta atualização não altera interfaces.

## Posição da pessoa selecionada no mapa

Os comandos de seleção e parada permanecem iguais. Para cada nova detecção do
ID selecionado, o nó lê `xyz`, `frame_id` e `stamp` da percepção e publica:

- `/rosie/vision/selected_person_position_camera` (`geometry_msgs/PointStamped`): medição original na câmera.
- `/rosie/vision/selected_person_position` (`geometry_msgs/PointStamped`): posição transformada para `map`.
- `/rosie/vision/selected_person_marker` (`visualization_msgs/Marker`): esfera de 20 cm no mesmo ponto 3D.

No RViz use Fixed Frame `map`, adicione Marker com o último tópico, Reliability
Reliable e Durability Transient Local. O perfil rosie.rviz já inclui esse display.
A esfera mantém namespace/id constantes; não deixa um rastro de marcadores.
Sua altura é a do ponto detectado, não uma projeção dos pés no chão nem um goal.

Verde: TF disponível no instante da imagem. Amarelo: aproximação com o último
TF disponível quando há extrapolação (`allow_latest_tf: true`, padrão). Nesse
caso o log informa a aproximação e o timestamp do ponto publicado é o do TF
usado; o tópico da câmera preserva o instante original da medição. Essa opção
serve à visualização e não foi validada para comandar movimentos. Pode produzir
erro enquanto o robô se move. `allow_latest_tf: false` exige o instante exato.
TF dinâmico mais recente com idade maior que `tf_max_age` (3 s) é recusado.

É necessária a cadeia TF entre a câmera e `map`; não é obrigatório um servidor
de ações Nav2. Sem TF, o ponto da câmera continua disponível, mas nenhum ponto
é publicado como se estivesse no mapa. O log informa o motivo. O timer de 10 Hz
repete tentativas de TF sem bloquear; cada mensagem recebida publica no máximo
um ponto no mapa. Não há limitador de 1 Hz para posições.

Ausência do ID, profundidade inválida, falha de TF, StopFollowing ou ausência de
mensagens por `position_timeout` (1 s) removem o marcador. A perda da pessoa não
altera o ID travado. PointStamped não tem mensagem de remoção: consumidores devem
observar seu timestamp e ausência de atualizações. O marcador tem lifetime de 1 s.
O timeout usa tempo desde o recebimento local; não mede toda a latência da câmera.

Validação com TF e mensagens simuladas, sem movimento:
`ROS_DOMAIN_ID=89 ROS_LOCALHOST_ONLY=1 /usr/bin/python3 src/rosie_perception/test/probe_person_position_ros.py`.

## Profundidade de pessoas em caixas largas

A profundidade de pessoas agora separa grupos por lacunas de profundidade (>12 cm)
na região interna da caixa (10–90% horizontal, 15–70% vertical). Escolhe o grupo
mais próximo com superfície conectada suficiente: pelo menos 3% da região
amostrada e 12 pixels, com largura/altura de pelo menos 3 pixels. A região é
subamostrada quando necessário para limitar seu maior lado a cerca de 160 pixels.
A mediana é calculada nessa superfície, não em toda a região incluindo a parede.
Pixels isolados próximos não bastam para determinar a distância.

`depth_pixel` informa o pixel usado para projetar `xyz`. Ele pertence à superfície
selecionada e fica próximo de seu centro e de sua profundidade mediana. O campo
`center` continua sendo o centro da caixa de detecção. O cálculo de objetos não
foi alterado. Superfícies sem suporte suficiente produzem distância/xyz ausentes.

Esta é uma heurística de primeiro plano, não segmentação da pessoa. Um objeto ou
outra pessoa em primeiro plano pode interferir. Se a câmera só fornecer distância
da parede, sem pixels de profundidade do corpo, a caixa sozinha não permite
identificar esse erro. Validar sentado, virando o corpo, abrindo os braços e com
oclusões na câmera real. Nenhum filtro temporal nem limite fixo de distância foi
adicionado: pessoas legitimamente distantes continuam podendo ser medidas.

## Giro visual da pessoa selecionada

O próprio processo `follow_person_node` calcula o erro horizontal do centro da
caixa do ID selecionado e publica `Twist` em `/cmd_vel`, com linear zero. Não usa
`/spin`, não envia goals e não publica em `/cmd_vel_safe`. O safety_governor e a
configuração do Nav2 não foram alterados. Os módulos Python person_turning e
person_centering são carregados pelo mesmo nó, não são nós adicionais.

FollowPerson inicia a seleção e permite o giro. StopFollowing limpa a seleção e
publica zero se o nó estava comandando. O giro para ao perder a pessoa, quando a
última recepção excede 0,6 s ou quando a imagem tem mais de 0,8 s. O timestamp é
validado com o relógio ROS da Pandora. Não exige profundidade nem TF do mapa.
A visualização da posição continua independente.

Parâmetros: velocidade angular máxima 0,35 rad/s, ganho 0,8, aceleração 0,6 rad/s².
Erro normalizado = (centro_x - largura/2)/(largura/2). Começa a corrigir acima de
0,14 em módulo; para abaixo de 0,08. Esta histerese evita ligar/desligar por ruído.
O sinal considera câmera frontal não espelhada. O centro continua sendo o da
caixa; abrir os braços pode deslocar essa referência, mesmo com profundidade correta.

**Limitação de integração:** esta etapa gira com navegação inativa. Por segurança,
o nó exige ser o único publicador descoberto em `/cmd_vel`. Outro publicador,
inclusive um Nav2/teleop ocioso, bloqueia o giro. Para testar, encerre esses
publicadores; mantenha bridge/safety_governor ativos. A simples presença de um
assinante não bloqueia. Ações Nav2 aceitas/em execução/cancelando também bloqueiam.
As ações monitoradas são configuráveis em centering_nav_actions, usando nomes ROS
absolutos padrão. Encerrar um servidor com ação ainda ativa pode manter o bloqueio;
nesse caso reinicie follow_person após encerrar a navegação.

Ao outro controlador aparecer, o nó deixa de publicar e não injeta zero sobre o
comando dele. O watchdog da base continua responsável pelo comando anterior se
nenhum novo comando chegar. Após o outro publicador desaparecer, aguarda 1 s
antes de retomar. Verificação do grafo ocorre a cada 0,1 s; descoberta DDS é
assíncrona. Isso é um bloqueio conservador, não um árbitro atômico de comandos.
Não execute controladores concorrentes contando com esse mecanismo como mux.
Centralização durante navegação não está implementada: exigirá integrar o erro
visual ao controlador Nav2, sem sobrescrever comandos já planejados.

`/rosie/vision/centering_status` (String JSON) informa state, selected_id, error,
centered, angular_z, other_cmd_vel_publishers e nav_actions_active. Estados:
TURNING, CENTERED, WAITING_PERSON, NO_SELECTION, DISABLED e YIELDING_CONTROL.
O estado CENTERED usa histerese: pode estar na banda de repouso mesmo com
centered=false, que exige a tolerância mais estrita de 0,08.

`ros2 param set /follow_person centering_enabled false` desativa o giro mantendo
seleção e posição. `true` reativa. Demais parâmetros são lidos na inicialização.
Reinicie a percepção após build/source. Os mesmos serviços e argumentos permanecem.

Teste sem robô: `ROS_DOMAIN_ID=89 ROS_LOCALHOST_ONLY=1 ROS_LOG_DIR=/tmp/rosie_turning_logs
/usr/bin/python3 src/rosie_perception/test/probe_person_turning_ros.py` (em uma linha).
Valida sentido, limites, perda de alvo, parada e bloqueio por outro publicador/Nav2;
não valida motores reais, frenagem física nem colisões durante a rotação.

## Navegação até alvo com Nav2 padrão

No computador do Nav2, use seu launch habitual `navigation.launch.py`.
Na Pandora: `ros2 launch rosie_perception perception.launch.py navigation:=true`.
Não é necessário instalar o pacote rosie_target_navigation nem usar seu launch.
Toda a integração atual fica no rosie_perception; safety governor não foi alterado.

O backend `target_navigation.py` envia NavigateToPose com behavior_tree vazio,
utilizando o BT padrão do Nav2. Atualiza o destino por preempção, sem cancelar
antes de cada atualização. Limite de 0,2 s entre mudanças (até 5 Hz), deslocamento
mínimo de 10 cm ou orientação de 0,15 rad, suavização alpha=0,5. A frequência real
fica limitada pela percepção, resposta do servidor e mudanças observadas.
Distância de aproximação: 1 m. Não reenvia um destino parado após chegar.

Perda do alvo/identidade, mensagem inválida, profundidade ausente, imagem vencida
ou TF indisponível interrompem apenas as atualizações: o Nav2 continua até o
**último destino efetivamente enviado**, incluindo a distância de aproximação.
Não calcula outro ponto usando a posição antiga da pessoa e a nova posição do robô.
O limite da imagem é 0,8 s e o de recebimento 0,6 s.
Ao chegar, aguarda reconhecer o alvo; não reenvia o destino nem inicia uma busca.
Se a pessoa reaparecer durante o trajeto ou depois da chegada, retoma as atualizações.
Por nome, pode reassociar outro ID confirmado; por ID, continua restrito ao ID escolhido.

`StopFollowing` cancela as ações do seguidor, inclusive uma solicitação ainda
aguardando aceitação. Uma nova seleção substitui a sessão anterior. Desabilitar
a navegação ou encerrar o nó também continua encerrando suas ações.
Durante o seguimento, falha/rejeição do Nav2 é reportada como `RETRYING` e não
encerra a seleção. Após `navigation_retry_interval` (2 s), tenta novamente usando
a posição válida mais recente. Sem observação válida, tenta o último destino
efetivamente enviado, sem recalculá-lo a partir da posição antiga da pessoa.
Uma posição idêntica também pode ser reenviada após falha; depois de chegar com
sucesso, continua sem reenviar o mesmo destino. `StopFollowing`, nova seleção e
desativação limpam as tentativas pendentes. Resultados de sessões/goals anteriores
não iniciam tentativas na sessão atual. Cancelamento recebido do servidor não
aciona esse mecanismo de repetição.
Um caminho permanentemente bloqueado pode continuar falhando: a repetição não
torna o destino alcançável. A aproximação finita (`tracking=False`) mantém `FAULT`
como resultado terminal e exige nova solicitação.
Sem watchdog customizado no NUC: queda total da Pandora/rede pode deixar o Nav2
concluir o último destino. StopFollowing depende da comunicação com o servidor.

Em `/rosie/navigation/approach_status`, `GOING_TO_LAST_GOAL` indica que o alvo
foi perdido, mas o destino permanece em execução/aceitação;
`WAITING_REACQUISITION` indica chegada a esse destino e espera pela pessoa.
Sem destino prévio, permanece em `WAITING_TARGET`.
`target_valid`, `last_goal_reached` e `last_goal` (x, y, yaw em map) detalham o estado.
`nav2_status`, `retry_count` e `retry_in_s` mostram o último resultado da ação,
as falhas desde a última chegada/seleção e o tempo até a próxima tentativa.
A seta azul continua mostrando o destino congelado, mesmo sem o marcador da pessoa.

Nav2 controla as velocidades e a orientação na aproximação distante. Perto,
um goal na posição da base solicita alinhamento pelo próprio Nav2.
A orientação do goal não garante centralização durante o deslocamento.

A esfera verde/amarela em `/rosie/vision/selected_person_marker` mostra a pessoa;
a seta azul em `/rosie/navigation/approach_marker` mostra o destino. Use Fixed Frame
`map` e displays Marker no RViz. A esfera independe da disponibilidade do Nav2.
Seu timestamp zero solicita o TF atual de exibição; as coordenadas e o timestamp
originais do PointStamped continuam preservados para diagnóstico/navegação.
Verifique `/rosie/navigation/approach_status` para bloqueios de navegação.

A geometria em target_approach.py e `reset(tracking=False)` seguem disponíveis
para futura aproximação finita de objetos; não há serviço de objetos nesta etapa.
O fallback aproximado de TF continua disponível, sujeito a erro temporal.

### Recuperação do cadastro após incerteza

O cadastro permite uma identidade ainda incerta após três observações consecutivas
com geometria estável. Isso não restaura a identidade anterior nem altera os limites
faciais. Nova ambiguidade durante a coleta continua cancelando o cadastro.
Use a action `RegisterPerson` para acompanhar a coleta e receber o resultado
de cancelamento, falha ou persistência concluída. O serviço de cadastro confirma
somente o início da coleta. Os comandos e respostas por tópico foram removidos.

### Alinhamento próximo pelo Nav2

Com navigation:=true, todo movimento usa NavigateToPose. Até 1,0 m de distância
horizontal no mapa, envia goal com XY da base e yaw apontando para a pessoa.
A partir de 1,4 m retoma aproximação; entre limites mantém o modo. A distância
usa o alvo observado e o TF mais recente da base (validado por tf_max_age).
A orientação usa a posição suavizada. Mudanças de modo atualizam imediatamente;
demais mudanças respeitam approach_interval/min_angle/min_distance.

Não cancela antes de atualizar, não depende de liberar cmd_vel e não usa /spin.
Depois de concluir um goal, uma mudança de orientação envia outro goal. Nav2
aplica suas tolerâncias de chegada e seu controlador, portanto o goal não garante
rotação perfeita no eixo nem centralização exata. Não alteramos esses parâmetros.
O giro direto anterior continua apenas com navigation:=false.

Parâmetros: approach_near_distance=1.0, approach_resume_distance=1.4.
Estado: /rosie/navigation/approach_status, campos target_distance, near_alignment;
ALIGNING_NEAR indica ação ativa de alinhamento. Seta azul mostra o goal solicitado.

### Continuidade por ID e direção visual

Ao selecionar por nome, o reconhecimento confirma inicialmente o ID. Enquanto
esse ID permanece visível de forma única, a perda de identificação facial não
interrompe o seguimento. Ausência, mensagens vencidas, ID duplicado ou confirmação
de outro nome interrompem essa continuidade; reconhecer o nome novamente permite
retomar com o mesmo ID ou outro. O status centering_status inclui selection_source
(name, track, waiting). Trocas silenciosas do tracker sem nova evidência facial
não podem ser descartadas apenas pelo número do ID.

A percepção publica camera_intrinsics com os parâmetros válidos da câmera. Perto,
o goal usa a direção do centro da box na imagem, transformada para map e corrigida
pela orientação de montagem da câmera. O ponto de profundidade continua servindo
para aproximação/distância, mas não define esse enquadramento visual. Sem calibração
ou TF da câmera, o destino usa a direção geométrica anterior. O status de navegação
informa heading_source (image/position). Atualiza yaw próximo a cada 0,03 rad de
mudança, respeitando o intervalo de goals. Não é um controlador de gimbal: a execução
continua no Nav2 e respeita a tolerância angular configurada no servidor. Nenhum
parâmetro do Nav2 foi modificado por esta mudança.

## Coordenadas para os olhos

`/rosie/vision/eyes_target` (`std_msgs/String`, JSON) publica somente o rosto
da pessoa selecionada por `FollowPerson`. Não há seleção de objetos, mudança
automática para outra pessoa próxima nem desenho/animação nesta etapa.
Funciona também com `navigation:=false`, sem depender de TF para map.

```bash
ros2 service call /rosie/vision/follow_person rosie_vision_interfaces/srv/FollowPerson "{name: 'Caio'}"
ros2 topic echo /rosie/vision/eyes_target
```

Exemplo de medição válida:

```json
{
  "valid": true,
  "position_valid": true,
  "reason": "tracking",
  "target_type": "person",
  "track_id": 72,
  "name": "Caio",
  "source": "face",
  "frame_id": "camera_color_optical_frame",
  "stamp": {"sec": 1792500000, "nanosec": 0},
  "age_s": 0.12,
  "pixel": {"x": 320.0, "y": 240.0},
  "normalized": {"x": 0.0, "y": 0.0},
  "depth_m": 1.5,
  "xyz": {"x": 0.0, "y": 0.0, "z": 1.5},
  "distance_m": 1.5
}
```

- `pixel`: centro da caixa do rosto detectado, em pixels da imagem RGB.
- `normalized`: centro (0, 0); esquerda/cima negativos, direita/baixo positivos,
  com bordas em aproximadamente -1 e +1. A imagem não é espelhada.
- `xyz`: metros no frame óptico da câmera; X direita, Y baixo, Z para frente.
- `depth_m`: profundidade mediana de uma região central do rosto, em metros.
- `distance_m`: distância euclidiana câmera–rosto calculada de XYZ.
- `valid`: coordenadas 2D utilizáveis. `position_valid`: XYZ/distância utilizáveis.
  Sem profundidade/calibração válida, a posição 2D pode continuar válida, com
  XYZ/distância nulos. A distância do corpo não substitui a medição do rosto.

O detector facial dá prioridade ao cadastro e depois à pessoa selecionada.
Reutiliza a detecção usada no reconhecimento e, enquanto a identidade está
confirmada/em espera, localiza o rosto sem executar novamente a rede de embeddings.
Mantém o orçamento `face_max_per_frame` e o intervalo `face_interval` (padrões 1 e 2).
Em cenas com muitas pessoas ou cadastro em andamento, a frequência pode diminuir.

Publica a cada mensagem de pessoas e por timer de 10 Hz. Repetições preservam o
timestamp original da medição; não são novas inferências. `eyes_target_timeout`
(padrão 0,8 s) limita idade da imagem, medição facial e tempo sem receber mensagens.
O consumidor deve respeitar `valid`, `position_valid` e a idade de `stamp`.
Ao detectar ausência do rosto, perda/ambiguidade do alvo, câmera parada ou
`StopFollowing`, publica `valid=false` e coordenadas nulas, com o motivo em `reason`.
Virar de costas pode invalidar o ponto facial sem apagar a identidade nem cancelar
o trajeto. Por nome, o tópico passa ao novo ID somente após confirmar a identidade.
