# Execução das provas — conferência de 14/11/2026

Referência: `~/ROSIE/Rulebook (1).pdf`, LARC 2026, páginas impressas 32–48.
Os resultados abaixo dependem dos retornos reais das Actions/Services. Aceitar um
pedido não significa concluir o movimento, reconhecer corretamente ou obter a
pontuação do árbitro. Os testes automatizados usam transportes simulados.

## Verbal Interaction — páginas 32–34

1. Iniciar com “Rosie, start verbal.” e aguardar o anúncio de prontidão.
2. Fazer seis perguntas, uma vez cada. A prova tem limite de cinco minutos.
3. Por preferência da equipe, cada pergunta continua exigindo a palavra de
   ativação na mesma fala. O regulamento não exige essa palavra. Além de Rosie, Rosy, Rozy e Rose,
   aceitar Rules, Rosen, Rosey, Rossie, Rozzy, Rosi, Rozi, Rozie e Rossi.
   As variantes funcionam em todas as tarefas, inclusive nos comandos de início
   e parada, como palavra inteira no início (também após cumprimento). Uma menção ao nome
   no meio de conversa não abre a escuta. Variantes não garantem zero descarte
   nem distinguem com certeza quem está falando.
4. Registrar a transcrição original inclusive quando rejeitada pelo filtro;
   só os comandos aceitos seguem para resposta e contagem das seis perguntas.
   Falas não captadas não podem ser contadas automaticamente como perguntas.
5. Usar o critério solicitado pela equipe: até dez segundos do fim da fala
   humana ao início da resposta. Fila, VAD, Whisper, Qwen e síntese consomem esse
   orçamento. A geração recebe somente o tempo restante; o retorno do TTS
   confirma o tempo final. Acima de dez segundos: `timeout`; sem retorno
   mensurável: `unverified`. A medição usa o início do processo de reprodução,
   não uma medição acústica do alto-falante.
6. Após a última resposta, anunciar o encerramento. Exportar somente o PDF desta
   execução, aguardando os dados de tempo do TTS. `answered` não significa que
   o árbitro julgou a informação correta. Perguntas de identidade usam os dados
   cadastrados da ROSIE; conhecimento geral continua sujeito a erro do modelo.

A posição do interlocutor (0,75–1 m e ±60°), os dois contextos divulgados e o
ambiente de prova devem ser preparados pela equipe conforme o regulamento.

## Personal Recognition — páginas 35–37

1. Iniciar e aguardar uma pessoa identificável na câmera. A ROSIE solicita o nome.
   Sem um nome válido, pergunta novamente a cada resposta inválida ou 15 segundos
   de silêncio. Não usa “Operator”, “Unknown” ou outro rótulo anônimo.
2. Enviar RegisterPerson com o nome informado e aguardar sucesso real. Se a
   tentativa falhar ou for rejeitada, anunciar nova tentativa e reenviar após
   essa fala terminar. Preservar o mesmo nome; nunca sobrepor ações de cadastro.
   Anunciar o fim do cadastro somente após o resultado de sucesso da Vision.
3. O operador entra no grupo; esperar pelo menos 60 segundos após o anúncio.
4. Anunciar “The waiting period is over. I'll turn around now.”, aguardar o
   término da fala, executar Spin de aproximadamente 180° e aguardar seu resultado.
5. Anunciar “I'll start counting the people in the crowd now.”. Após a fala,
   solicitar CountPeople e aguardar a contagem confirmada.
6. Dizer a quantidade e anunciar o início da identificação:
   “I can see 3 people in the crowd. I'll start identifying the registered operator now.”
   Após essa fala, reidentificar pelo nome cadastrado confirmado pela Vision (`identified=true`), usando
   uma imagem nova recebida depois do anúncio de identificação.
7. Anunciar “I found Alex in the crowd. I'll approach the registered operator now.”
   Aguardar a fala terminar e enviar `/rosie/vision/approach_person` com o nome
   cadastrado, `id=-1` e `personal_recognition.approach_distance` (padrão: 1 m).
   A aproximação é dirigida ao operador, sem selecionar outra pessoa como alternativa.
8. Após chegada e parada confirmadas, e com as evidências do operador/grupo
   persistidas, anunciar encerramento e gerar o PDF. Limite: cinco minutos,
   incluindo as novas tentativas de nome/cadastro. O cancelamento continua disponível.
   Fotos recebidas antes da aproximação não encerram a tarefa antecipadamente.

A pessoa responde à apresentação e depois entra no grupo; espera, giro,
contagem, identificação, anúncios e aproximação são sequenciados automaticamente.
Não é necessário cadastrar um ponto do grupo no mapa. A Vision calcula o destino
usando a posição da pessoa, profundidade e TF; Nav2 e
`navigation_enabled:=true` continuam necessários. O ID retornado por
RegisterPerson não é usado como track_id. Perda do alvo interrompe a aproximação;
STOP_UNCONFIRMED mantém o bloqueio de movimento, sem declarar conclusão.

**Ordem configurada pela equipe:** a sequência acima foi solicitada em
16/11/2026. O nome obrigatório e as tentativas também são opções da equipe. O texto do regulamento consultado descreve aproximar-se do grupo
antes de procurar o operador e anunciar a contagem ao final. A implementação
atual reconhece e anuncia antes de aproximar-se especificamente do operador;
essa diferença não é apresentada como uma alteração do regulamento.

## Navigation and Follow Me — páginas 38–40

1. Iniciar a tarefa: a ROSIE anuncia “Starting Navigation and Follow Me. I'm
   entering the arena.” e navega a `entrance`, um ponto logo **dentro** da arena.
   A espera pela porta continua desativada por solicitação da equipe
   (`navigation_follow.wait_for_door=false`). O §6.3, passo 5, exige esperar
   a abertura da porta; o início imediato é uma opção operacional da equipe,
   não uma equivalência à regra.
2. Após confirmar a chegada à entrada: “I've entered the arena. I'm going to
   waypoint one.” Navegar ao waypoint 1 e anunciar a chegada. Seguir ao
   waypoint 2 e anunciar a chegada e a espera pelo operador.
3. No waypoint 2, o operador se apresenta: “Rosie, my name is Alex”. A ROSIE
   envia RegisterPerson; depois do sucesso, envia FollowPerson e anuncia que
   está pronta, explicando “Rosie, stop following me”. Só então o operador
   começa a caminhar naturalmente.
4. O operador conduz a ROSIE ao waypoint 3 da prova e dá o comando de parada.
   Aguardar o resultado terminal da Vision confirmando que parou. Então dizer
   “Okay, I've stopped following you. I'm returning to waypoint two.” e retornar.
   **WP3 continua sendo uma etapa do regulamento, mas não requer ponto no mapa
   nem verificação TF pela Interaction.** O comando do operador determina o
   fim do trecho guiado (§6.3, passos 8–9). Não há alegação de confirmação
   espacial independente; o PDF registra `stop_location_source=operator_command`.
5. Após chegar novamente ao waypoint 2: “I've reached waypoint two again. I'm
   heading to the exit.” Navegar a `exit`, localizado **fora** da arena, depois
   da porta indicada. Só com sucesso: “I've reached the exit and left the arena.
   The Navigation and Follow Me task is complete.”

Os anúncios de chegada aguardam o resultado real da navegação. O procedimento
controla suas falas, sem a segunda fala genérica do cliente de navegação, e
aguarda o término dos anúncios intermediários antes de iniciar o próximo trecho.
Não cria fila de comandos ou falas. Stop/cancel continuam disponíveis.

Cadastre os pontos com os nomes padrão abaixo. Para outros nomes, altere os
parâmetros correspondentes no nó `/rosie_interaction` antes de selecionar a tarefa:

| Nome sugerido no mapa | Parâmetro ROS | Posição |
| --- | --- | --- |
| `entrance` | `navigation_follow.entrance_location` | Logo dentro da porta de entrada |
| `waypoint_1` | `navigation_follow.waypoint_1` | Primeiro destino definido pela organização |
| `waypoint_2` | `navigation_follow.waypoint_2` | Segundo destino; encontro com o operador e retorno |
| `exit` | `navigation_follow.exit_location` | Fora da arena, depois da porta de saída |

`entrance` é a grafia em inglês; se o mapa usar `Entrace`, configure esse nome
exato em `navigation_follow.entrance_location`. Não é necessário cadastrar WP3.
Os nomes são configuráveis; o arquivo `config/competition_params.example.yaml`
traz os quatro exemplos. A posição e orientação devem ser cadastradas no mapa
real. Somente ao habilitar `wait_for_door=true`, a Vision precisa disponibilizar
a detecção de abertura; o launch da Interaction não inicia a câmera nem a Vision.

### Comando avulso “Rosie, follow me”

Fora da prova, a Interaction consulta as pessoas visíveis em
`/rosie/vision/persons`. Uma identidade confirmada, recente e sem ambiguidade
permite cumprimentar o usuário: “Hi, Alex! Good to see you again.” Só depois
do término dessa fala e de conferir novamente a identidade ela solicita FollowPerson.
Com várias pessoas, o comando sem nome seleciona a mais próxima somente se as
distâncias válidas a distinguirem das demais; isso não identifica quem falou.

Para uma pessoa desconhecida, a ROSIE pergunta “Before I follow you, what's your
name?”. A resposta pode ser “My name is Alex”. Ela repete a pergunta se não
obtiver um nome válido; não registra um operador anônimo. Em seguida diz
“Thanks, Alex. Please look at my camera while I register you.” e solicita
RegisterPerson para o track selecionado. Se o registro falhar, anuncia uma nova
tentativa e tenta novamente, sem enviar registros simultâneos. Após o sucesso,
aguarda a Vision publicar a identidade confirmada e diz “You're registered,
Alex. Nice to meet you!”. Depois desse cumprimento, inicia o seguimento.

Perda da pessoa ou identidade ambígua impede iniciar o movimento. A preparação
tem limite total de três minutos; “Rosie, stop following me”, “Rosie, cancel”
ou “Rosie, stop task” a cancelam. Durante o cadastro, o bloqueio de outras
ações permanece até chegar o resultado terminal da Action. Comandos recebidos
durante a preparação não ficam em fila para execução posterior.

**Navigation and Follow Me conserva o próprio cadastro no waypoint 2:** sua
transição RegisterPerson → FollowPerson não passa pelo diálogo avulso e não
repete o registro nem o cumprimento adicional.

## Object Recognition and Manipulation — páginas 41–43

1. Navegar à área de coleta configurada e esperar a chegada.
2. Obter um novo frame de até dez objetos. Para detecções com confiança de pelo
   menos 0,5, solicitar CountObject por classe. Na Vision 766ddbb, isso produz
   uma foto anotada por objeto e envio automático ao SubmitEvidence.
3. Aguardar as fotos persistidas cobrirem os IDs/nomes/classes da cena selecionada.
   Uma única foto não encerra a análise dos demais objetos. Fotos sem vínculo
   com a cena não autorizam manipulação. Falta de evidência impede prosseguir.
4. Selecionar até cinco objetos das classes explicitamente aprovadas e enviar
   PickAndPlaceMany. Com `object_manipulation.auto_transfer=true`, essa transição
   é automática. O padrão seguro `false` mantém autorização manual para ensaios;
   deve ser configurado antes da execução autônoma.
5. Anunciar os objetos a partir do feedback de coleta. A Manipulation executa
   coleta, deslocamento e colocação conforme seu contrato. Aguardar o resultado
   terminal e registrar quantidades reais. IDs de tracking da Vision e da
   Manipulation não são tratados como se fossem a mesma identidade.
6. Cinco entregas confirmadas podem encerrar como `completed`; menos de cinco
   fica `partial`, mesmo que a Action tenha concluído o pedido menor com sucesso.
   Gerar somente o PDF da tarefa executada. Limite: cinco minutos.

### Alternativa: Object Recognition Only, sem garra

- Ativar com **“Rosie, start object recognition.”** (ou “start object recognition only”).
  **“Rosie, start objects.”** continua selecionando a prova original com manipulação.
- Parar com **“Rosie, stop object recognition.”** ou **“Rosie, stop task.”**.
- Não precisa de ponto de coleta no mapa. Após o anúncio inicial, observa
  `/rosie/world/objects` (posições medidas por câmera/profundidade/TF). Se ainda não
  houver alvo permitido, gira com o servidor exclusivo `/rosie/interaction/object_scan`,
  limitado a 0,5 rad/s. Uma detecção precisa persistir por três observações em pelo
  menos um segundo. Prefere um alvo próximo de outros objetos permitidos.
- Confirma o término do giro antes de chamar `/rosie/navigation/navigate_to_object`
  com o ID da memória espacial, orientação para o objeto e folga de 0,5 m entre
  sua superfície estimada e o perímetro do robô. Não confunde esse ID com o ID da
  imagem da Vision. A busca/aproximação tem limite de 120 s dentro dos cinco minutos
  totais. Falta de profundidade/TF/percepção recente impede a aproximação.
- Após chegada confirmada e Navigation sinalizar `busy=false, blocked=false`:
  **“I've reached the collection area. I'm checking the objects.”** Aguarda o fim
  da fala e uma cena nova. Filtra pelo catálogo e confiança mínima de 0,5; congela
  até dez instâncias. Solicita imagens anotadas via CountObject e aguarda persistência
  e vínculo das imagens cobrindo os IDs escolhidos. Não percorre toda a arena:
  busca a área de coleta e reconhece a cena observada após a aproximação.
- Anuncia cada instância uma única vez, aguardando o término de cada fala.
  Exemplo: **“Object 1. Name: cup. Class: Tableware.”** O nome e a categoria vêm
  do catálogo explícito; o PDF também preserva o rótulo bruto e o ID da Vision.
  IDs/tracks repetidos ou caixas com sobreposição de 80% ou mais tornam a cena
  ambígua: aguarda outra leitura. Dois copos separados continuam sendo duas
  instâncias. A cena congelada impede recontagem por troca posterior de tracking.
- O catálogo `config/object_recognition_catalog.yaml` é **provisório para testes**:
  dish/plate, bowl, cup, napkin (Tableware), fork, knife, spoon (Cutlery), exemplos
  da §3.3.4. A lista oficial de pelo menos 30 objetos ainda não foi recebida.
  Ao recebê-la, preencher nomes, categorias, fotos de referência e correspondências
  exatas em `detector_classes`; selecionar o arquivo por `object_recognition.catalog_path`.
  Isso não treina a Vision: ela precisa reconhecer os rótulos configurados.
  Não inferimos peso, conteúdo ou material pela classe genérica do detector.
- Depois de todos os anúncios: **“Object recognition is complete. I identified N
  objects. No objects were moved.”** O término confirmado dessa fala fecha a
  execução e gera seu PDF `ObjectRecognitionOnly`, com imagens anotadas, IDs,
  nomes, classes, categorias disponíveis e anúncios confirmados. Menos de dez
  objetos não é apresentado como reconhecimento dos dez. O PDF explicita que
  `completed` se refere apenas a este procedimento de reconhecimento; coleta e
  entrega permanecem em zero. Interrupções/falhas preservam as evidências obtidas.

Não há pedido de ajuda humana, carga na bandeja ou uso da garra. A seção 6.4
(páginas 41–43) prevê reconhecimento de nome e classe separadamente (10×20 cada),
PDF identificável por objeto, cinco minutos e penalidades de falso positivo
(–40 por nome/classe incorretos). O teto teórico dessas duas linhas é 400 pontos,
mas a aceitação dos rótulos e a pontuação são da arbitragem. A execução sem garra
não cumpre as etapas de coleta/colocação da prova completa. A ajuda do barman e
cliente do Restaurante não faz parte desta alternativa.

## Restaurant e Restaurant Assisted — páginas 45–48

Duas seleções distintas, com o mesmo atendimento de **dois clientes**, pedidos de
**um a três itens** e limite total de **quinze minutos**:

- **“Rosie, start restaurant.”**: procedimento original com manipulação.
- **“Rosie, start restaurant assisted.”** ou **“Rosie, start assisted restaurant.”**:
  bandeja fixa carregada pelo barman e descarregada pelo cliente, sem solicitar
  Actions de manipulação.
- **“Rosie, stop task.”** para a seleção atual; também aceitos
  **“Rosie, stop restaurant.”** e **“Rosie, stop restaurant assisted.”** para
  a seleção correspondente. Não há troca automática entre os dois modos.

### Atendimento compartilhado

1. Iniciar junto ao bar, **de frente para o barman**. Registrar a posição e a
   orientação atuais com TF válido e `/rosie/maps/add_location`. Anunciar
   **“Sure, I'm starting the Restaurant task. I'll look for a customer now.”**
   (ou “Restaurant Assisted task.”). A busca aguarda o fim desse anúncio e a
   confirmação do registro do bar.
2. Girar procurando um gesto com a mão nas poses publicadas pela Vision. O giro
   dedicado `/rosie/interaction/restaurant_scan` usa Nav2, costmap e footprint,
   com limite de **0,5 rad/s**, sem modificar `/spin` das demais provas. Exige
   gesto de um único track estável em pelo menos três imagens recentes durante
   um segundo. Solicita parada e **aguarda o resultado terminal** do giro antes
   de solicitar `/rosie/vision/approach_person` para aquele track. Não executa
   ApproachRaisedHand simultaneamente. Após a chegada confirmada, salva a posição
   de atendimento como `restaurant_table_1` ou `restaurant_table_2`.
3. Perguntar **“Hi! I'm Rosie. What's your name?”**. O cliente responde seu nome.
   Nome ausente/inválido é perguntado novamente; não cadastrar cliente anônimo.
4. Dizer **“Nice to meet you, Alex. Please look at me while I register you.”**.
   Após terminar a fala, solicitar RegisterPerson para o track abordado. Cadastro
   malsucedido é repetido até sucesso ou limite da tarefa. A foto anotada enviada
   pela Vision precisa ser recente, conter o mesmo nome e track, ser salva e
   vinculada à execução. Sem foto válida em 30 segundos após o cadastro, encerrar
   com falha explícita, sem simular cadastro completo.
5. Perguntar **“Thank you. What would you like to order?”**. Receber e repetir o
   pedido de 1–3 itens do menu configurado, terminando com **“Is that correct?”**.
   Só seguir após confirmação positiva; negativa abre um novo pedido.
6. Dizer **“Thank you. I'll get your order from the bar.”**, aguardar o fim da fala
   e navegar ao bar. Comunicar **“Hello! The customer ordered … Could you prepare
   these items, please?”**.
7. Coletar/entregar conforme o modo abaixo, mantendo os itens associados à mesa.
8. Depois da entrega completa, dizer **“Thank you. Enjoy your order. I'll return
   to the bar now.”**. Navegar ao bar somente depois da fala terminar.
9. Após o primeiro retorno confirmado, dizer **“I'm ready for the next customer.”**.
   Depois da fala, reiniciar a busca por giro, ignorando o cliente já atendido.
   Depois da segunda entrega e do segundo retorno confirmado, dizer
   **“Both orders have been delivered. I am back at the bar. Restaurant is complete.”**
   (ou **“Restaurant Assisted is complete.”**). Encerrar e exportar apenas o PDF
   dessa execução.

Cada retorno ao bar usa a orientação inicial salva, de frente para o barman.
Na espera do próximo cliente, a ROSIE gira novamente para procurar o salão; não
supõe um ângulo fixo entre bar e mesas. Uma volta a velocidade constante de
0,5 rad/s levaria 12,6 segundos; aceleração, obstáculos e parada alteram esse tempo.
A busca tem limite de 120 segundos e para se os dados da câmera deixarem de ser
recentes. Sem confirmação de parada, não começa outra movimentação.

No bar, o comando **“Rosie, repeat the order”** repete **“The customer ordered …”**
com os itens e quantidades confirmados. Não pede autorização para repetir e não
repete coleta nem entrega. Se estava aguardando a confirmação de carga, retoma
essa espera após a fala. O comando só repete um pedido existente na etapa do bar.

Cadastro por nome/foto e retorno ao bar após cada entrega são requisitos da equipe;
não se apresentam aqui como obrigações textuais adicionais do regulamento.

### Coleta e entrega no original

As Actions confirmam cada transferência do bar para a bandeja e da bandeja para
**a mesa** do cliente. O robô retorna à posição de atendimento salva após carregar
os produtos. Nenhum aceite de goal conta como entrega. Permanecem necessárias as
validações existentes de bandeja, IDs e destinos da manipulação; o novo assistido
não habilita nem contorna essas travas do original.

### Coleta e entrega no assistido

No bar: **“Please place [items] securely on my tray. Are all the ordered items
securely on my tray? You can say: Yes, Rosie.”**.

O barman coloca todos os itens e responde **“Yes, Rosie.”**. Só então o robô diz
**“Thank you. I'll bring your order to the table now.”**, espera a fala terminar e
navega à mesa salva.

Na mesa: **“Here is your order. Please take all your items from my tray and place
them on your table. Have you taken all your items and placed them on your table?
You can say: Yes, Rosie.”**.

O cliente retira todos os itens, coloca-os na mesa e responde **“Yes, Rosie.”**.
São aceitos também **“Rosie, yes”**, **“yes”**, **“No, Rosie”** ou **“no”** dentro da
janela aberta depois da pergunta. “No” ou silêncio nunca confirma entrega nem
inicia navegação. A pergunta é repetida quando necessário; a espera continua
sujeita ao limite total de quinze minutos. A confirmação não passa pelo Qwen.
Uma resposta duplicada fora da janela não confirma a próxima etapa.

**Regulamento local consultado:** o barman pode ajudar a carregar quando solicitado,
e o cliente pode retirar os itens, mas ambas as assistências estão sujeitas a
penalidades de manipulação (−50 por DEM; tabela da p. 48, máximos aplicáveis por pedido).
Os itens precisam terminar na mesa. A bandeja fixa carregada por humanos não
estabelece o bônus da bandeja solta manipulada pelo robô. O PDF registra
`human_confirmed` / `human_confirmed_on_table` e as respostas humanas, sem inventar
Actions ou calcular a pontuação dos juízes.

O regulamento também exige contato visual ao receber o pedido e proíbe mapear o
local antecipadamente. O cadastro ocorre de frente ao cliente; o contato visual
real e a aproximação precisam ser verificados no robô. As instruções ao barman
são dadas pela própria ROSIE (até um minuto, conforme o regulamento), não pela
equipe. O estado do mapa deve respeitar as condições oficiais de início.

**Limites ainda presentes:** a foto de cadastro cobre o cliente alcançado; se a
aproximação falha antes disso, ainda falta a foto validada do cliente apenas
detectado exigida para esse crédito. O PDF explicita essa falta. O regulamento
orienta assumir indisponibilidade de comunicação sem fio/computação externa;
a dependência do Whisper na Pandora precisa ser conferida com a organização.

## Antes dos testes físicos

Preencher o YAML baseado em `config/competition_params.example.yaml` e iniciar
Navigation, Vision e Manipulation necessários. `tools/rosie_preflight.py --profile
competition` exige CountObject e ApproachPerson; WaitForDoorOpen é opcional, usado apenas quando
a espera da porta estiver habilitada. Discovery confirma presença/tipo, não sucesso físico.

A rede NUC–Pandora, câmera/profundidade, geometria do grupo, colisões e movimentos
precisam de validação no robô. Nenhuma dessas ações físicas foi executada durante
esta revisão de código.


## Anúncios revisados

As frases abaixo são da implementação; o regulamento determina os conteúdos
necessários, não este texto literal. Os anúncios de início/encerramento de todas
as provas também atendem à preferência da equipe.

| Prova / evento confirmado | Declaração |
| --- | --- |
| Início de cada prova | “Sure, I'm starting the … task.”; Verbal: “Starting Verbal Interaction. Ready for six questions.” |
| Cadastro confirmado pela Vision | “I've finished memorizing you, Alex!” (usa o nome cadastrado) |
| Personal, fim da fala de cadastro | “Please join the crowd. I'll wait for one minute.”; a espera começa após a fala de cadastro terminar |
| Personal, antes de girar | “The waiting period is over. I'll turn around now.”; espera a fala terminar |
| Personal, antes de contar | “I'll start counting the people in the crowd now.”; espera a fala terminar |
| Personal, contagem confirmada / início da identificação | “I can see N people in the crowd. I'll start identifying the registered operator now.”; identifica após a fala |
| Personal, identidade confirmada | “I found Alex in the crowd. I'll approach the registered operator now.”; aproxima após a fala |
| Personal, falha no cadastro | “I couldn't finish registering you. I'll try again. Please look at me.”; repete após a fala |
| Personal, chegada ao operador e evidências confirmadas | “Personal Recognition is complete.” |
| Navigation, início imediato | “Starting Navigation and Follow Me. I'm entering the arena.” |
| Navigation, chegada à entrada (dentro da arena) | “I've entered the arena. I'm going to waypoint one.” |
| Navigation, chegada ao waypoint 1 | “I've reached waypoint one. I'm going to waypoint two.” |
| Navigation, chegada ao waypoint 2 | Anuncia chegada e pede “Rosie, my name is …” |
| Navigation, cadastro solicitado | “Please face my camera while I memorize you.” |
| FollowPerson aceito | “I'm ready to follow you. At the stopping point, say 'Rosie, stop following me'. Please walk at your normal pace.” |
| Parada solicitada pelo operador e confirmada pela Action | “Okay, I've stopped following you. I'm returning to waypoint two.” |
| Retorno confirmado | “I've reached waypoint two again. I'm heading to the exit.” |
| Saída confirmada | “I've reached the exit and left the arena. The Navigation and Follow Me task is complete.” |
| Objects, feedback de coleta | “I've found the …”, uma vez por índice de coleta |
| Objects, resultado final | “Object Recognition and Manipulation is complete. I delivered N of five objects. (Parcial: is incomplete.)” |
| Restaurant, pedido recebido | Repete os itens e solicita confirmação antes de ir ao bar |
| Restaurant, chegada ao bar | “Hello! The customer ordered … Could you prepare these items, please?” |
| Restaurant / Assisted, duas entregas e retorno final confirmados | “Both orders have been delivered. I am back at the bar. Restaurant [Assisted] is complete.” |
| Verbal, após a última resposta | “Verbal Interaction is complete. All six questions have been processed.” |
| Parada manual durante uma Action | Primeiro avisa que está aguardando a parada; após o resultado terminal, “… has ended.” |

Falhas geram a razão da interrupção, sem anúncio de sucesso. O início de uma
Action não é usado como confirmação de chegada ou entrega. Em Verbal Interaction
não é solicitada confirmação/repetição da pergunta oficial.
