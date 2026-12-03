# Integração da Visão com Interaction e Manipulação

As tarefas de Visão usam `rosie_vision_interfaces`; o envio de imagens usa
`rosie_evidence_interfaces`. Compile a mesma versão dos contratos nos computadores
participantes antes de iniciar os nós. `FindObject.Result` inclui os campos de
identificação descritos abaixo. O receptor da Interaction, armazenamento remoto
e geração de PDF não são implementados neste pacote.

## Cadastro e reidentificação

`/rosie/person/register` usa a action `RegisterPerson`. Os cadastros ficam em
`rosie_perception/data/people` com build por symlink; consulte
[`data/README.md`](../data/README.md) para instalações comuns e substituição de caminhos.
O reconhecimento continua automático pelo rosto. `/rosie/vision/persons`
(`std_msgs/msg/String`, JSON) informa `identified`, `person_id`, `name`,
`track_id` e os estados de identidade. `person_id` é o cadastro;
`track_id` é uma trajetória temporária.

## Aproximação da pessoa reconhecida

Action `/rosie/vision/approach_person`, tipo `rosie_vision_interfaces/action/ApproachPerson`,
servida pelo nó `follow_person`. Equivale ao `ApproachRaisedHand`, com a
**identificação da pessoa alvo** como gatilho no lugar da mão levantada: espera o
alvo ser identificado, vai até ele, para a `distance` metros e **termina**; não
continua seguindo (para isso existe `FollowPerson`).

| Campo da goal | Padrão | Semântica |
| --- | --- | --- |
| `name` | vazio | Nome cadastrado. Só seleciona quem estiver com o rosto confirmado com esse nome; tem prioridade sobre `id` |
| `id` | -1 | `track_id`, usado com `name` vazio. -1 com `name` vazio escolhe a pessoa mais próxima |
| `distance` | 1.0 | Distância de parada até a pessoa, de 0,3 a 5,0 m |
| `timeout_seconds` | 120.0 | Prazo total da tarefa, incluindo a espera pela identificação do alvo |
| `target_loss_timeout` | 5.0 | Tempo máximo sem posição utilizável do alvo **depois** de selecionado |

Com `name`, envie o mesmo texto usado em `RegisterPerson`. A goal pode ser enviada
antes de a pessoa aparecer: a action fica em `WAITING_TARGET` até o rosto ser
confirmado (ou até `timeout_seconds`) e só então se move.

- Feedback (`state` em maiúsculas): `WAITING_TARGET` (aguardando identificar o
  alvo, ou alvo momentaneamente sem posição), `TARGET_SELECTED`, `APPROACHING`,
  `TARGET_LOST` (uma vez, ao vencer `target_loss_timeout`) e `STOPPING`.
  Inclui `selected_id` e `distance`.
- Resultado: `success`, `code`, `message`, `selected_id` (track) e `final_distance`.
  `SUCCEEDED` significa que o Nav2 concluiu o destino de parada, não apenas que a
  pessoa foi vista. Demais códigos: `TARGET_LOST`, `TIMEOUT`, `CANCELED`,
  `NAVIGATION_FAILED`, `NAVIGATION_DISABLED`, `STOPPED`, `STOP_UNCONFIRMED`.
- A goal é **recusada** se a navegação estiver desativada (`navigation_enabled:=false`),
  se outra action de movimento da Visão estiver ativa ou se os parâmetros forem inválidos.
- Usa a profundidade da pessoa e o TF `map` → `base_link`; os destinos são
  enviados ao Nav2 em `/navigate_to_pose`.

```bash
ros2 action send_goal --feedback /rosie/vision/approach_person \
  rosie_vision_interfaces/action/ApproachPerson "{name: 'Ricardo', distance: 1.0}"
```

## Aviso verbal de perda

Action `/rosie/vision/follow_person`, tipo `rosie_vision_interfaces/action/FollowPerson`:

1. `feedback.state == "WAITING_TARGET"`: posição utilizável ausente, ainda dentro
   do prazo de recuperação. Pode ser ausência da pessoa, profundidade ou TF.
2. `feedback.state == "FOLLOWING"`: posição recuperada dentro do prazo.
3. `feedback.state == "TARGET_LOST"`: emitido uma vez ao vencer
   `target_loss_timeout` (5 s por padrão). A Interaction pode disparar a fala
   aqui, deduplicando pelo UUID da goal.
4. `STOPPING` pode aparecer enquanto se confirma o encerramento do Nav2.
   Normalmente o resultado é `success=false`, `code="TARGET_LOST"`, status
   `ABORTED`. Cancelamento concorrente ou parada não confirmada podem resultar
   em `CANCELED`/`STOP_UNCONFIRMED`; o feedback de perda não garante parada física.

Os valores são **maiúsculos**, incluindo `TARGET_LOST`. O mesmo coordenador
também fornece esse feedback para `ApproachRaisedHand` e `ApproachPerson` após
selecionar um alvo.
O cliente deve tratar o resultado final mesmo se não receber o feedback.

## Objetos

`/rosie/vision/objects` (`std_msgs/msg/String`) contém `objects`, timestamp,
frame e dimensões da imagem. Cada item inclui:

| Campo | Semântica |
| --- | --- |
| `name` | Rótulo do catálogo; por padrão, o nome da classe do detector |
| `class_name`, `class_id` | Classe normalizada e ID no conjunto de modelos carregado |
| `category` | Classe oficial da competição em `config/object_catalog.yaml`, ou `unknown` |
| `object_id` | `sessão:classe:track`; nulo sem rastreamento |
| `track_id` | ID temporário do rastreador |
| `confidence`, `bbox`, `center` | Confiança e geometria em pixels |
| `distance_m`, `xyz` | Posição quando há profundidade/calibração válida |

`object_id` permanece durante a trajetória e diferencia reinicializações do nó.
Não promete identidade física após perda de rastreamento. `class_id` também não
é um identificador de inventário estável entre versões dos modelos.
`object_catalog` permite fornecer outro YAML.

### Catálogo e classes oficiais

A competição divulga uma lista de objetos com nome oficial e classe (em 2026:
Drinks, Cleaning supplies, Pantry items, Fruits, Snacks). A prova Object
Recognition and Manipulation pontua o nome e a classe de cada objeto em
separado e penaliza classe errada. `config/object_catalog.yaml` liga cada classe
do detector ao nome e à classe oficiais:

```yaml
classes: [Drinks, Cleaning supplies, Pantry items, Fruits, Snacks]
objects:
  coke: {name: Coke, class: Drinks}
```

- A chave é o nome da classe no modelo YOLO; `name` é o nome oficial.
- Com `classes` presente, um objeto com classe fora da lista impede o nó de
  iniciar, com a linha errada na mensagem. A grafia é corrigida para a oficial
  (`drinks` vira `Drinks`). Sem `classes`, qualquer classe é aceita.
- O YAML usa os termos da regra (`classes`/`class`). Os nomes antigos
  (`categories`/`category`) impedem o nó de iniciar, com a instrução de troca.
  Os tópicos e o `FindObject` continuam com o campo `category`.
- Só entra no catálogo o que está na lista oficial. Um objeto fora dele continua
  detectado, com o nome do detector e `category: unknown` no tópico e no
  `FindObject`; nas evidências ele segue **sem classe** (ver abaixo).
- Depois de editar o YAML, reinicie o nó. Não é necessário build.

`FindObject.Result` inclui os mesmos `name`, `category`, `object_id` e `class_id`,
além dos campos anteriores. No resultado ROS, ID de objeto ausente é string
vazia e ID de classe ausente é -1. A consulta continua usando o nome/alias da classe.

## Imagens locais

O log vem habilitado. Cada inicialização cria `data/log/log_N/people` e
`data/log/log_N/objects`. Recortes atuais incluem caixa, rótulo e JSON com
metadados do frame. Nomes: `caio-01.jpg`, `caio-02.jpg`, `bottle-01.jpg` etc.
**Pessoas são gravadas somente a cada nova confirmação facial por nome**,
correspondente à mensagem `Track ... confirmado como ... (face, ...)`.
Pessoas desconhecidas e identidades apenas mantidas pelo rastreamento não
geram fotos. Cada nova revalidação facial gera a próxima imagem numerada.
**Objetos só são gravados e enviados quando pedidos.** Um `FindObject` concluído
com sucesso grava o recorte do objeto retornado; um `CountObject` bem-sucedido
grava um recorte por objeto contado. Objetos apenas visíveis, sem pedido, não
geram arquivo nem envio. Cada pedido gera suas imagens, mesmo para um objeto já
fotografado antes.
**Cada `CountPeople` bem-sucedido com ao menos uma pessoa** grava
`people/personal-recognition-crowd-NN.jpg`: o frame inteiro que foi contado, com
uma caixa e um rótulo `nome #ID` (ou `person #ID`) por pessoa.
As imagens de pedidos vêm sempre do mesmo frame usado na resposta; se ele não
estiver mais disponível, a resposta é dada normalmente e um aviso informa que a
imagem não foi gerada.
`log_interval_seconds` está obsoleto e é ignorado, inclusive se for 0. A mesma
foto pode ser retransmitida após falha de rede, mantendo seu UUID para o receptor
deduplicar; isso não cria outro arquivo. Frames repetidos pelo timestamp ou
antigos não criam novas evidências.
Imagens completas anotadas continuam disponíveis em `/rosie/vision/image`
quando `publish_image:=true`, independentemente do log local.

```bash
ros2 launch rosie_perception perception.launch.py
# Para não gravar imagens locais:
ros2 launch rosie_perception perception.launch.py log_enabled:=false
```

## Envio automático dos JPEGs salvos

O contrato utilizado é o pacote independente `rosie_evidence_interfaces`,
que deve ser compilado também no computador da Interaction.

- Service: `/rosie/interaction/submit_evidence`.
- Tipo: `rosie_evidence_interfaces/srv/SubmitEvidence`.
- Cada gravação bem-sucedida em `data/log/log_N` enfileira o próprio JPEG.
  Os bytes enviados são idênticos ao arquivo: não há nova captura ou recompressão.
- `kind` é `person` ou `object`, `annotated=true`, `image.format="jpeg"`.
  O header mantém frame e timestamp de origem.
- `names`, `classes` e `ids` têm **uma entrada por caixa desenhada no JPEG**, na
  mesma ordem. `names`: nome confirmado da pessoa (vazio se desconhecida) ou nome
  do objeto no catálogo. `classes`: `person` para pessoas; para objetos, a
  **classe oficial do catálogo** (`Drinks`...), ou string vazia quando o objeto
  não está no catálogo. A classe do detector não é enviada como classe: ela já
  é o nome. O texto desenhado no recorte de objeto é `nome (classe)`.
  `ids`: nunca vazios e distintos dentro da imagem — `track_id` para pessoas,
  `object_id` para objetos, e `untracked-N` para uma detecção ainda sem trajetória.
- `label` por tipo de imagem:

  | Imagem | `label` | Entradas |
  |---|---|---|
  | Recorte de pessoa confirmada por rosto | `Personal Recognition: <nome>` | 1 |
  | Frame da multidão, após `CountPeople` | `Personal Recognition: crowd` | uma por pessoa contada |
  | Recorte de objeto pedido | nome do arquivo, ex. `bottle-01` | 1 |

  A prova Personal Recognition aceita imagens `person` cujo label começa com
  `Personal Recognition`. O frame da multidão tem exatamente a quantidade
  retornada pelo `CountPeople` que o gerou; se o operador estiver identificado
  nele, a mesma imagem comprova operador e multidão. Caso contrário, o recorte
  da próxima confirmação facial do operador comprova o operador.
  Mais de 30 pessoas em um frame não geram a imagem da multidão (limite do receptor).
- `evidence_id` é um UUID por imagem, salvo no JSON local e mantido nas tentativas.
  A resposta contém `success` e `message`; sucesso indica persistência no receptor.

O envio vem **habilitado** em ambos os launches. Recortes de pessoas continuam
sendo gravados (e enviados) somente em novas confirmações faciais por nome.
Pessoas desconhecidas aparecem apenas no frame da multidão, e objetos apenas
quando pedidos. Apenas novas gravações desta execução
entram na fila: sessões antigas não são reenviadas automaticamente.

```bash
# Compilar o contrato e a Visão no workspace:
python3 -m colcon build --symlink-install --packages-select \
  rosie_evidence_interfaces rosie_vision_interfaces rosie_perception
source install/setup.bash
ros2 launch rosie_perception perception.launch.py
# Para manter somente a gravação local:
ros2 launch rosie_perception perception.launch.py evidence_enabled:=false
```

`evidence_receiver` permite substituir o nome do receptor. A comunicação é
assíncrona e não bloqueia a percepção aguardando respostas. Se o Service estiver
indisponível, a fila aguarda até que ele apareça. Ela contém caminhos, não cópias
de todas as imagens em RAM. A fila tem até `evidence_queue_size` arquivos (256 por
padrão), mais o envio corrente; quando cheia, novos arquivos continuam no disco
e um aviso informa que não entraram na fila.

`evidence_timeout` limita cada espera a 5 s. Falhas, recusas ou timeouts são
repetidos após `evidence_retry_seconds` (2 s), até `evidence_max_attempts` (3).
Todas as tentativas usam o mesmo UUID e JPEG para o receptor deduplicar. Ao
esgotar tentativas, o arquivo permanece local e um aviso identifica a falha.
O encerramento não espera indefinidamente pela rede nem persiste a fila de envio.
Arquivos acima do limite contratual de 4 MiB permanecem locais com aviso.
`evidence_max_age` continua limitando a idade do frame na captura do log;
ela não descarta um JPEG já salvo por ficar aguardando o receptor.

A proposta anterior `ReceiveVisualEvidence`/`SendVisualEvidence` não é usada
pelo nó. Não é necessário chamar `/rosie/vision/send_evidence`.
O receptor, seu armazenamento e os PDFs pertencem à Interaction.

## Abertura da porta — observação de profundidade

`door:=true` inicia o nó opcional `door_observer`. Ele oferece somente a action
`/rosie/vision/wait_for_door_open` (`WaitForDoorOpen`), sem service duplicado.

```bash
ros2 launch rosie_perception perception.launch.py door:=true
ros2 action send_goal /rosie/vision/wait_for_door_open \
  rosie_vision_interfaces/action/WaitForDoorOpen \
  '{timeout_seconds: 60.0, require_closed: true}' --feedback
```

O robô deve permanecer parado com a região configurada voltada à porta.
`config/door.yaml` define ROI normalizada, distâncias e confirmação temporal.
O padrão exige primeiro região fechada (até 1,2 m) e depois aberta (a partir de
1,8 m), ambas estáveis por 0,5 s e pelo menos três frames. Pelo menos 90% dos
pixels da ROI precisam satisfazer a condição; profundidade zero, NaN, infinita,
fora do alcance ou antiga nunca conta como espaço livre. `require_closed=false`
permite confirmar uma cena já aberta. Estados: `UNKNOWN`, `STABILIZING`,
`CLOSED`, `OPEN`; resultado de sucesso `code="OPEN"`, falha `TIMEOUT` e
cancelamento `CANCELED`. Requests simultâneos são recusados.

Isso observa afastamento de uma superfície na ROI, **não classifica semanticamente
uma porta nem garante largura/altura livre para atravessar**. Não chama Nav2,
não publica velocidade e não inicia travessia. Limiares/ROI precisam ser
calibrados na montagem real. Ausência de retorno além do alcance é desconhecida,
mesmo se a porta estiver aberta. A implementação usa RealSense por hipótese;
integração com LiDAR e validação física ainda não foram feitas.

## Validação sem câmera

Build e unitários usam as interfaces geradas, imagens sintéticas e diretórios
temporários. Eles verificam perda/reaquisição, arquivos numerados, metadados,
confirmação/timeout do receptor e abertura com profundidade inválida/antiga.
Isso não substitui testes de imagem real, rede entre computadores ou movimentação.
