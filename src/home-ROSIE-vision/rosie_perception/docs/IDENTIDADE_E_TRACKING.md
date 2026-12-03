# Identidade, rastreamento e ciclos

Somente embeddings faciais normalizados são comparados com amostras persistentes,
usando a média top-5 existente, limiar e margem entre primeira e segunda identidade.
O corpo nunca é usado para descobrir uma identidade. Movimento, caixas e profundidade
somente validam a continuidade da identidade que já foi confirmada pelo rosto.

O detector facial roda no recorte superior do corpo, em intervalos configurados.
Exige um único rosto elegível, confiança, tamanho, nitidez, landmarks finitos e posição
compatível. Faces dentro da região da cabeça de outra pessoa são excluídas.
Regiões de cabeça com interseção >15% da menor área suspendem extração; sobreposições de
corpos com cabeças separadas são toleradas, inclusive pessoas ao fundo.
O tamanho estimado da cabeça é limitado pela altura corporal, para que braços
abertos não ampliem a região. Cruzamentos usam regiões levemente recuadas
(7,5% por borda) para não interpretar um contato de poucos pixels como troca.
Não há seleção automática do maior rosto quando dois são detectados.
Reconhecimento aceita rostos a partir de 24 px; abaixo de 40 px exige confiança
de detecção >= 0,75. Cadastro exige 40 px. O limiar de identidade continua 0,60,
com margem 0,08 e duas confirmações. Os embeddings continuam compatíveis com
os cadastros existentes de `buffalo_s`.

`recognition_state`: active → confirmed ou exhausted. Cada chamada real à rede de
embedding reserva exatamente uma execução **antes** da inferência. Detecção de rosto
sem embedding não conta. Erro após iniciar embedding conta, para não extrapolar.
Comparação desconhecida/ambígua e recusa de lock encerram a segunda execução.
Confirmação pode encerrar antes, conforme `identity_confirmations` (1–2; padrão 2).
`recognition_attempts` é o contador real; `candidate_hits` continua sendo evidências
consecutivas e nunca deve ser confundido com esse contador.

Um ciclo parcial (uma execução) sem avançar por `recognition_idle_timeout=3.0`
segundos é descartado automaticamente por um timer. O contador volta a 0/2 e a
próxima extração válida começa em 1/2, sem sair da câmera. Isso não interrompe
inferências em andamento, cadastros ou identidades confirmadas; o cooldown de
ciclos esgotados permanece independente.

Um novo ciclo é autorizado pela política YAML `recognition_retry_frames` após o
cooldown em **frames processados**, ou pela revalidação periódica
`face_revalidate_frames`, ou por perda da confiança de uma trajetória confirmada.
Não há serviço adicional. O estado transitório e histórico são limpos; orçamento
volta a 0/2. Não há resultados faciais assíncronos: o executor é sequencial.
A máquina também recusa evidências fechadas e de gerações antigas.
O cadastro tem seu próprio número de amostras e não é ciclo de reconhecimento.
O cooldown padrão é 15 frames; `face_interval=2` aplica-se desde a última tentativa
de cada pessoa, com primeira tentativa imediata. `face_max_per_frame=1` limita
o custo em multidões. Cadastro tem prioridade; os outros tracks são atendidos
pela tentativa mais antiga, evitando que um rosto ausente bloqueie os demais.

`identity_state`: detected, confirmed, temporarily_without_face ou uncertain.
Enquanto o rosto não é amostrado/visível e a trajetória é confiável, o nome é mantido.
Virar de costas ou obter uma comparação inconclusiva na revalidação mantém o nome.
Uma comparação positiva com outra identidade oculta o nome anterior e exige
duas evidências para confirmar a nova. A tolerância de movimento também considera
a altura corporal, para não encolher excessivamente quando a caixa afina numa virada.
Sobreposição de cabeças, cruzamentos, salto incompatível ou
perda além da janela configurada marca incerteza. O nome deixa de ser publicado
até nova confirmação facial. Evidências parciais são descartadas ao perder a
trajetória; cadastros em andamento são cancelados ao retornar de uma ausência.

Uma falha breve de detecção mantém a identidade somente se o ByteTrack devolver
o mesmo ID, com movimento/profundidade compatíveis, sem ambiguidade durante a
oclusão. Os limites `track_grace_frames=45` e `track_grace_seconds=3.0` precisam
ser respeitados simultaneamente. A velocidade considera quantos frames passaram.
Esses limites se aplicam a detecções ausentes. O tempo gasto dentro de YOLO ou
InsightFace não invalida uma pessoa observada em todos os frames processados.
Uma pausa real entre o fim do processamento e a próxima imagem continua sujeita
ao limite temporal, mesmo que o contador de frames não tenha avançado.
Uma pessoa que ocupa a última caixa/posição prevista durante a ausência invalida
a continuidade. Um novo ID sempre precisa de reconhecimento facial.

`tracking_state` informa `stable` ou `uncertain` para a geometria atual.
`tracking_reacquired=true` sinaliza a primeira observação após uma ausência breve
verificada. A identidade pode permanecer incerta após a geometria estabilizar;
a estabilização isolada não recupera nomes. Não são publicadas detecções previstas
durante a ausência. O seguidor pausa nesse intervalo.

O pipeline alimenta ByteTrack com `tracking_conf=0.10`, associa primeiro a partir
de `track_high_thresh=0.25` e só inicia trajetórias com `new_track_thresh=0.50`.
Detecções fracas sustentam pessoas já rastreadas, mas não criam novos IDs.
Após uma ausência, uma detecção fraca também pode reativar o mesmo ID perdido:
`lost_recovery_frames=45`, `lost_recovery_seconds=3.0` e IoU mínimo de 0,60
com a caixa prevista. É necessária uma única detecção compatível, sem outra
trajetória ou caixa de pessoa sobreposta. A confiança publicada permanece a
original; nenhuma detecção é criada quando o detector não vê a pessoa.
A recuperação usa a atualização Kalman do ByteTrack e não transfere nomes
entre IDs. As verificações posteriores de cruzamento e identidade continuam
valendo, mesmo quando o tracker reativa um ID.
Objetos publicados passam pelo limiar do modelo de origem (`conf`/`custom_conf`).
O buffer interno de 90 frames ajuda na reassociação; ele não autoriza conservar
um nome por todo esse período. A janela da identidade é separada e menor.

As duas predições são fundidas antes da associação. Classes homônimas compartilham
um ID de classe e passam por supressão de caixas duplicadas (`merge_iou=0.60`).
Cada classe tem um ByteTrack independente: um objeto não pode absorver o ID de
uma pessoa. IDs públicos são únicos entre todos os rastreadores e não são
reaproveitados durante a vida do processo.
Pessoas associadas usam a caixa suavizada pelo ByteTrack, como no fluxo original
`YOLO.track`, tanto para recorte facial quanto para profundidade e continuidade.

A configuração segue o [fluxo de associação do ByteTrack documentado pela Ultralytics](https://docs.ultralytics.com/modes/track/).
Esses limites são um ponto inicial de ajuste; disponibilidade e trocas de identidade
em oclusões reais ainda dependem da câmera, da cena e da frequência efetiva.

## Profundidade e desempenho

Para um corpo continuamente observado e já identificado pelo rosto, uma falha
de profundidade não revoga a identidade. Saltos de 0,60 m ou mais são retidos:
`depth_status=depth_jump`, `distance_m=null`, `xyz=null`, com a leitura original
em `measured_distance_m` para diagnóstico. O último valor não é reapublicado
como posição atual. Uma leitura compatível retoma imediatamente; um novo nível
exige três medições consecutivas dentro de 0,20 m da primeira, sem intervalos
maiores que 1 s. Profundidade ausente interrompe essa confirmação.
Cadastro, trajetórias ainda não confiáveis e retorno após ausência mantêm a
verificação conservadora de profundidade. Cruzamentos e saltos de geometria
continuam exigindo confirmação facial; este filtro não limpa essas incertezas.
`tracking_reason` e `identity_reason` distinguem acompanhamento, recuperação,
cruzamento, ausência expirada, geometria incompatível e rosto conflitante.

Profundidade é aceita até `depth_max_age` e precisa ter dimensões RGB. A mediana da
ROI usa valores finitos entre 0.15 e 10 m, com pelo menos cinco pixels válidos.
16UC1 é convertido de mm para m. Falhas retornam null, sem impedir detecção.
XYZ usa intrínsecos finitos e CameraInfo com dimensões/frame compatíveis. São
coordenadas no frame óptico RGB: x à direita, y abaixo, z à frente; não há TF2 no nó.
O consumidor deve transformar se precisar de map/base_link.

`max_processing_hz=15` limita processamento sem reduzir resolução ou trocar modelo.
Filas RGB/profundidade usam BEST_EFFORT, KEEP_LAST=1. Reconhecimento é amostrado;
confirmados são revalidados periodicamente e esgotados aguardam cooldown.
Imagem anotada continua desabilitada por padrão; não há gravação contínua de frames.
As sessões ONNX usam `face_cpu_threads=2`, sem espera ativa entre execuções,
conforme as [opções de threads do ONNX Runtime](https://onnxruntime.ai/docs/performance/tune-performance/threading.html).
O provider CUDA é utilizado quando disponível; a instalação atual oferece apenas CPU.
Falha de carga facial permite nova carga após 30 segundos; erros de frame são
registrados com limitação de frequência. A inferência ainda é síncrona no callback: sob carga o nó descarta frames em vez de
acumular fila. Publicadores JSON mantêm QoS e nomes anteriores.
`identity_misses_to_reset_candidate` é aceito por compatibilidade, mas não controla
mais o ciclo: uma comparação negativa já interrompe evidências consecutivas.

