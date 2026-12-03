# GPSR / Service: entrada na arena e três comandos de planejamento

## Vocabulário dos planos teóricos

Os locais são texto livre informado no comando; este planejador não consulta
o mapa nem exige waypoints cadastrados. Uma origem ou destino explícito pode
ser usado no plano mesmo que não exista na arena atual. Correções ortográficas
óbvias (`oficce` → `office`) não devem trocar o local referido. Isso não significa
que a Navigation física consegue resolver esse destino.

O erro do teste de 27/11 para o objeto mais pesado no `oficce cabinet` veio de
JSON e `</think>` gerados dentro do campo `target` de `report`, não de cadastro
do mapa. O schema agora restringe esses caracteres também durante a geração;
o validador identifica o passo corrompido sem apresentá-lo como local desconhecido.

Busca de objetos usa `find_object`; busca de pessoas usa `find_person`, mantendo
nome, gesto ou postura solicitado. A entrega a uma pessoa é descrita por
`find_person` seguido de `handover`; `place` representa colocar em uma superfície.
Para retirar e entregar no mesmo cômodo, não se repete a navegação até ele.
O montador do plano elimina navegação repetida ao local corrente (sem outra
navegação ou seguimento entre elas) e insere `find_person` antes de `handover`
se aquele destinatário ainda não foi localizado ali. Usa somente o destinatário
que o modelo indicou; não inventa nomes ou locais. Os relatórios conservam tanto
a resposta bruta do Qwen quanto a proposta após esse ajuste. Isso não comprova
que o destinatário ou os demais objetivos foram interpretados corretamente.
Pedidos pelo objeto mais leve/pesado agora geram planos de **peso relativo estimado**,
conforme o regulamento local, p. 15: navegar, identificar candidatos, comparar
estimativas com `estimate_lightest` ou `estimate_heaviest` e relatar o resultado.
Não se inventa objeto vencedor, valor em gramas ou sensor de pesagem. Pedidos de
pesagem efetiva (`weigh`) continuam indisponíveis.

Informações destinadas a uma pessoa usam `tell`, com `target` para o destinatário
e `information` para o assunto. Por exemplo, encontrar Emma no quarto e informar
a afiliação da equipe gera `navigate bedroom`, `find_person Emma` e
`tell Emma / my team's affiliation`. A fala preserva o destinatário e o assunto;
`report` continua destinado a resultados de observações. `tell` não é `handover`.
O montador também insere a busca do destinatário antes de `tell` quando necessária.
O assunto é obrigatório em `tell`; os demais passos não aceitam esse campo.

Saudação e apresentação são operações distintas: `greet` cumprimenta a pessoa
selecionada; `introduce_self` descreve a apresentação usando nome, equipe e papel
de `rosie_identity.ROSIE_FACTS`. Não usa `[Your Name]` nem inventa identidade.
Os nomes dos convidados continuam vindo do comando, não dos exemplos do prompt.

`guide_person` significa **conduzir**: o alvo é a pessoa e `destination` é o
destino obrigatório. `Escort Parker from the armchair to the shelf` propõe ir à
poltrona, localizar Parker e pedir que acompanhe a ROSIE até a estante.
Isso difere de `follow_person`, em que a ROSIE segue a pessoa.

`tell_day` propõe consultar o relógio local para informar dia/data à pessoa
selecionada. Não fixa uma data no prompt nem inventa a resposta durante o plano.
Gestos e posturas, como braço esquerdo levantado, são preservados no destinatário.

O schema de geração agora exige os campos específicos de cada operação:
`operation`/`target` para passos comuns, mais `information` em `tell`, ou
`destination` em `guide_person`. Campos inesperados e placeholders são recusados
com diagnóstico explícito. Validar o formato não comprova correção semântica.

A ficha da §5.3, p. 47, distingue demonstrar um plano gerado (3 × 100 pontos)
da execução dos comandos. Gerar e falar o plano não comprova execução nem
garante pontuação; a coerência semântica ainda precisa ser avaliada.

Esses nomes pertencem ao **plano anunciado**, não são novos servidores ROS.
O executor físico não foi ampliado. A integração futura de `find_person` deve
validar os seletores disponíveis; a de entrega deve conciliar o contrato de
manipulação (que informa retirada de `handover`) com o servidor local (que ainda
o lista). Não assumir que essa entrega física está disponível só pelo plano.

## Descrições de pessoas no planejamento teórico

Por autorização da equipe, o procedimento atual de **classificação e declaração
de planos** e seus testes estáticos aceitam condições de postura na teoria,
sem recusar o comando apenas por isso. Exemplo: “Count the sitting persons in
the kitchen” deve propor ir à cozinha, contar **pessoas sentadas** e informar
o resultado. Não se substitui esse pedido por contar pessoas em geral.

O texto é enviado integralmente ao Qwen e preservado no relatório do teste.
A declaração utiliza a postura presente no alvo do passo proposto pelo modelo.
Aparência física (inclusive roupas) também é aceita no planejamento teórico,
preservando a seleção inteira: “person wearing a black jacket” não vira “person”.
Isso não afirma que a Vision tenha implementado esse reconhecimento.
O compilador experimental de execução física mantém seus bloqueios anteriores.

**Pendente — GPSR-person-filters:** integrar e validar filtros de aparência e
postura da Vision no contrato
de execução/contagem antes de executar esses planos fisicamente. Atualmente
`CountPeople` não retorna contagem por postura. Nesta etapa, a ROSIE apenas
descreve o plano; não observa, diferencia ou conta posturas na prática.

## Correções de intenção nos planos

Após a resposta do Qwen, `gpsr_plan_grounding.py` reconhece formatos completos
de comandos e reconstrói a ordem com as entidades do próprio pedido. Inclui
contagem, comparação, seguir/acompanhar, apresentação, perguntas e entrega.
Não contém uma lista fixa de nomes, objetos ou locais. Se houver cláusulas
adicionais ou referências ambíguas fora desses formatos, não corrige apenas
um pedaço do comando; permanece a validação normal da resposta do Qwen.
Isso não é uma garantia semântica para todas as frases do gerador.

Os pedidos “go to L, then locate X and grasp it and deliver it to me” e
“navigate to L, then locate P and follow them to D” também possuem interpretação
local completa. Para esses formatos, um plano reconstruído integralmente do
comando pode substituir passos inválidos do modelo; o plano final continua
sujeito à validação. Um móvel isolado como “sofa” não pode ser alvo de busca,
seguimento ou condução de pessoa: a sessão pede repetição em vez de anunciá-lo.
Descrições como “person sitting on the sofa” continuam válidas. Isso não
recupera palavras perdidas pelo Whisper nem adivinha o comando original.

Entregas para pessoas também aceitam `take / pick up / grasp` e
`bring / deliver / give`. A frase do gerador “Navigate to the bed then look for
a Sponge and grasp it and give it to Arthur in the office” produz seis etapas:
ir à cama, localizar e pegar a esponja, ir ao escritório, localizar Arthur e
entregar. Não acrescenta saudações/condução nem aumenta o limite de oito etapas.

Os formatos do lote 2741 também preservam roupa em “people in L are wearing X”,
tratam “find an object in L then take it and deliver it” como entrega (sem guiar
o destinatário) e acrescentam a chegada ao local antes de “salute/greet ... and
follow/escort”. Seguir e conduzir continuam operações diferentes. Cláusulas
adicionais, condições e negações não são eliminadas por essas regras.

`follow_person_to` significa seguir a pessoa até o destino; `guide_person`
significa conduzi-la. Entregar um objeto não implica conduzir o destinatário.
“Bring me X from L” inclui buscar X em L, pegá-lo, retornar à posição inicial
do solicitante, localizá-lo e entregar. Essa posição é uma referência do plano,
não um waypoint inventado ou consultado no mapa.

`estimate_thinnest`/`estimate_thickest` comparam espessura estimada;
`estimate_smallest`/`estimate_largest` comparam tamanho estimado;
`estimate_lightest`/`estimate_heaviest` comparam peso estimado.
`listen_question` precede `answer_question`; não se inventa uma resposta antes
de ouvir a pergunta. Todas essas operações permanecem exclusivamente teóricas.

O relatório estático mantém a resposta bruta e identifica planos sujeitos a
essas regras com `origin=qwen_with_command_grounding`. Portanto o resultado
final não deve ser usado como nota de interpretação do Qwen sozinho.

## Teste estático pelo microfone

Encerre a Interaction no NUC e mantenha Whisper e Qwen ativos na Pandora:

```bash
cd ~/ROSIE/src/home-ROSIE-interaction
external/rosie-vad/venv/bin/python tools/rosie_gpsr_mic_probe.py
```

O teste mostra três comandos do mesmo gerador oficial descrito abaixo.
Pressione Enter, espere **FALE AGORA** e leia **“Rosie, [comando exibido]”**.
O EMEET grava durante 12 segundos (ajustável com `--seconds 20`, máximo 20).
É captura de duração fixa, sem Silero; este teste valida Whisper, wake word e
interpretação, não a segmentação automática de áudio da Interaction.

Usa o contexto geral configurado do Whisper e as aliases atuais da wake word.
Só envia ao Qwen a transcrição ouvida após a wake word; o comando de referência
não é colocado no prompt do Whisper nem substitui a transcrição. Sem wake word
ou com apenas “Rosie”, solicita nova gravação. Exibe transcrição, classificação,
passos e declaração proposta no terminal; não fala pelo alto-falante nem importa
ROS ou envia ações. Mantém o perfil de inferência da tarefa GPSR.

Após cada tentativa: **Enter** avança, **r** repete e **q** encerra. Ctrl+C
também encerra preservando resultados. As três posições são casos de teste,
não a contagem de comandos válidos da tarefa em competição. Erros ficam no
relatório e podem ser repetidos. `--seed NUMERO` permite comparar os mesmos
comandos com o teste direto. `--source`, `--whisper-url`, `--url` e `--output`
permitem escolher microfone, servidores e relatório.

O JSON `/tmp/rosie_gpsr_mic_<data>.json` guarda referência, transcrição e resposta
do Qwen para distinguir falhas de escuta e interpretação. O áudio não é salvo.
Revisão semântica continua manual; não há execução física.

## Teste estático com o gerador oficial

No NUC, sem iniciar a tarefa nem chamar serviços ROS:

```bash
cd ~/ROSIE/src/home-ROSIE-interaction
python3 tools/rosie_gpsr_official_static.py --url http://192.168.0.30:8080
```

Gera três comandos, envia sequencialmente à mesma função `explain_command` usada
pela tarefa e mostra **a frase de cada comando seguida do plano proposto em
inglês**, com os rótulos `FRASE 1/3:` e `PLANO PROPOSTO:`, por padrão.
Use `--verbose` para exibir também classificação, operações, tempos,
seed e caminho do relatório. Erros continuam visíveis na saída de erro.
Não usa microfone, TTS, ROS, navegação ou manipulação. A Interaction pode ficar
desligada; o servidor Qwen precisa estar acessível. Evite consultas simultâneas
ao Qwen se quiser medir a latência sem concorrência.

Mantém `thinking=false`, amostragem padrão do servidor, sem `max_tokens` e sem
timeout HTTP do cliente, como a sessão GPSR. Ctrl+C encerra e salva o resultado
parcial. O limite de oito passos do contrato atual continua sendo validado.
Recusas antecipadas pela política local aparecem no JSON e no modo `--verbose`
como `local_policy`, separadas
das respostas `qwen`; não são acertos atribuídos ao modelo.

O relatório JSON em `/tmp/rosie_gpsr_static_<data>.json` contém comandos, seed,
versão do gerador, requisições, respostas brutas, propostas e duração. Para
repetir a mesma rodada, use `--seed NUMERO` registrado no JSON ou no modo verbose; isso reproduz
os comandos, não garante respostas idênticas do modelo. `--output CAMINHO`
escolhe o relatório e `--generate-only` apenas lista os comandos.

Fonte: [CommandGenerator da RoboCup@Home Latin America](https://github.com/RoboCupAtHomeLatinAmerica/CommandGenerator),
commit `2bb864fa5cad826836008a999a2d476117a57359`. O programa baixa essa versão
na primeira execução, verifica SHA-256 e mantém o ZIP em
`external/rosie-command-generator/` (ignorado pelo Git). Reutiliza a gramática,
os quatro leitores de tabelas e a seleção oficial de uma rodada de três comandos
(pessoas, objetos, misto, depois embaralhamento). Carrega somente as definições
dos leitores, sem a interface de QR code e sem instalar suas dependências gráficas.

As tabelas são as incluídas nesse repositório; não representam necessariamente
o catálogo atualizado do evento ou os pontos do nosso mapa. Limitações dos
leitores originais, como omitir alguns nomes/objetos compostos, são preservadas.
Comandos incompatíveis com as capacidades atuais não são retirados da amostra.
Não há gabarito semântico oficial nesse teste: valide se o plano mantém todas
as ações, entidades e ordem pedidas, sem inventar etapas. JSON válido não
significa interpretação correta. Este teste não valida execução física.

A Interaction mantém seu launch habitual. O procedimento executa fisicamente
apenas a entrada e o posicionamento para receber comandos. Os pedidos recebidos
são classificados pelo Qwen e seus planos são anunciados; os passos desses
planos ainda não são despachados aos módulos. A execução geral com YASMIN é
um trabalho separado, em andamento.

## Pontos e ativação

Cadastre os pontos `Start`, `Entrance` e `StartHuman` no mapa. A equipe posiciona
inicialmente a ROSIE em `Start`, fora da arena, orientada para a porta.
`StartHuman` é reutilizado como ponto de recebimento dos comandos, conforme
solicitado pela equipe; o local físico do Instruction Point depende do árbitro.

No NUC, reinicie a Interaction após o build, usando o comando habitual:

```bash
cd ~/ROSIE
source install/setup.bash
ros2 launch rosie_interaction interaction_nuc_emeet.launch.py
```

## Sequência

1. **“Rosie, start service.”** Também aceita **“Rosie, start GPSR.”**
   Anuncia: **“The GPSR procedure has started. I'm waiting for the entrance door to open.”**
2. Depois da fala, chama `WaitForDoorOpen`, em
   `/rosie/navigation/wait_for_door_open`, sem destino e com `timeout_seconds=0`.
   Usa o mesmo adaptador da inspeção: exige observação de porta fechada e depois
   aberta, com resultado terminal bem-sucedido. Feedback isolado não libera a navegação.
3. Chama `NavigateToLocation` para **Entrance**. Não envia navegação até `Start`,
   pois a posição inicial é preparada pela equipe.
4. Após chegada confirmada, anuncia:
   **“I've entered the arena. I'm going to the command reception point.”**
5. Ao terminar essa fala, chama `NavigateToLocation` para **StartHuman**.
6. Após chegada confirmada, anuncia:
   **“I've arrived at the command reception point. I will take three commands,
   one at a time, and describe the proposed steps without executing them.
   Please say Rosie followed by your command.”**
7. Recebe um comando com wake word, consulta o Qwen e anuncia a proposta numerada.
   Exemplo: **“Rosie, go to the kitchen and count the forks.”** A proposta esperada
   é ir à cozinha, localizar os garfos, contar os visíveis e informar o resultado.
   Essas ações propostas não são executadas: ela permanece em `StartHuman`.
8. Repete até **três comandos**. Após a terceira resposta, anuncia
   **“The GPSR planning procedure is complete.”** Não pergunta se deseja continuar
   e não abre um quarto comando na mesma sessão. O fluxo normal da Interaction
   é restaurado quando a fala final termina.

**“Rosie, stop service”**, **“Rosie, stop GPSR”**, **“Rosie, stop the task”** ou
**“Rosie, cancel”** cancela o procedimento. Durante uma action, solicita cancelamento
mas aguarda o resultado terminal antes de liberar a seleção da tarefa. Durante
fala, aguarda sua conclusão antes de anunciar o cancelamento. Respostas tardias
do Qwen são ignoradas. Falha na porta ou na navegação encerra esta tentativa com
um aviso, sem receber comandos em uma posição não confirmada.

## Limites, ferramentas e regulamento

O §5.3 do `rulebook.pdf`, páginas 45–47, estabelece **três comandos** e tempo
máximo oficial de **7 minutos**. Cada comando pode conter várias ações.
A pontuação distingue entendimento, demonstração de plano e execução. Esta
versão cobre a entrada e o anúncio dos planos, não a solução física dos pedidos;
a atribuição de pontos pertence ao árbitro. As confirmações de chegada só são
registradas após resposta bem-sucedida da navegação.

Mantida a solicitação anterior de não encerrar automaticamente por tempo:
não há prazo para responder nem timeout HTTP no cliente Qwen deste procedimento.
O limite oficial do árbitro continua aplicável. Um pedido de esclarecimento ou
erro de rede/modelo não consome comando; uma resposta com plano ou recusa de
capacidade consome um dos três. Os comandos recebidos enquanto ela navega,
processa ou fala não formam fila. Wake word é obrigatória em cada fala.

A consulta usa pensamento desabilitado, sem teto de tokens enviado pelo cliente,
com amostragem padrão do servidor. A proposta individual tem no máximo oito passos;
validação do formato não comprova interpretação correta. O modelo não pode criar
contagens observadas. A sessão não acumula histórico de conversa na memória ou
no prompt. Um HTTP cancelado pode continuar processando remotamente: uma nova
sessão aguarda a liberação desse único slot GPSR, separado da NLU normal.

Parâmetros ROS (padrões): `gpsr.start_location=Start`,
`gpsr.entrance_location=Entrance`, `gpsr.command_location=StartHuman`.
O serviço `/rosie/interaction/start_gpsr` (`std_srvs/srv/Trigger`) também inicia
a mesma sequência. Não mantenha outro controlador de entrada (`start_gate` ou
`go_to_entrance`) executando simultaneamente; o início é recusado nesse caso.
