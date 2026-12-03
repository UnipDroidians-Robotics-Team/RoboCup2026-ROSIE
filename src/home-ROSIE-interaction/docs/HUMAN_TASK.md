# Human Robot Interaction

Base: `~/ROSIE/rulebook.pdf`, §5.1, páginas impressas 35–39, revisão
2026-05-11. Implementação atualizada em 2026-11-26.

## Estado e ativação

O fluxo está ligado ao `interaction_node`, STT, controle de parada e PDF oficial.
Os testes automatizados usam transportes simulados; não validam movimento físico.
Whisper e Qwen continuam na Pandora. Esta tarefa não depende do Qwen para decidir
nomes, bebidas, etapas ou destinos.

Início normal: **“Rosie, start human.”**
Início assistido: **“Rosie, start human assisted.”**
Ambos usam o mesmo launch; o comando escolhe o modo antes de verificar os servidores.
Ambos encerram após as apresentações mútuas, sem receber bolsa ou seguir o anfitrião.
Esses comandos (ou o botão/serviço correspondente) iniciam a **preparação**:
a equipe coloca a ROSIE em `start`, ela navega para `human`, aguarda a chegada
com a orientação salva no waypoint, aguarda **10 segundos**, sem anunciar o tempo, e inicia
oficialmente o modo escolhido. Não é necessário responder “Rosie, start”.
Parada: **“Rosie, stop human.”**, **“Rosie, stop the task.”** ou **“Rosie, cancel.”**.
Serviços: `/rosie/interaction/start_human`, `/rosie/interaction/start_human_assisted`
e `/rosie/interaction/stop_procedure`. Para parar o assistido: “Rosie, stop human assisted.”
Alternativa de início por botão: publicar `std_msgs/msg/String` em
`/rosie/interaction/start_task`, com `data: human` ou `data: human_assisted`.
Esse tópico só inicia tarefas; não recebe respostas nem comandos de parada.
A wake word é obrigatória em cada resposta, inclusive nome e bebida. Toda pergunta
lembra: “Please start your answer with Rosie.”
Os comandos antigos de reception/practice permanecem removidos.

```bash
cd ~/ROSIE
source install/setup.bash
ros2 launch rosie_interaction interaction_nuc_emeet.launch.py
```

O comando acima inicia a Interaction; movimento só começa quando a preparação é
solicitada e seu anúncio termina. Servidores ausentes impedem o início.
A inspeção de disponibilidade não testa fisicamente a navegação ou a garra.

## Passo a passo

Preparação extra, fora do procedimento oficial:

- A equipe posiciona a ROSIE em `start`; não há ação para retornar a esse ponto.
- Após selecionar Human ou Human Assisted, diz **“I'll go to human to prepare.”**
- Chama `NavigateToLocation` para `human` (ou o fallback Nav2 já existente).
  A orientação deve estar salva nesse waypoint; não há giro independente.
- Só após sucesso terminal, diz **“I've reached human. I'm getting ready to begin.”**
- Ao terminar a fala, aguarda 10 segundos e abre o registro oficial/PDF.
  Stop/cancel interrompe também essa espera. Não aguarda resposta nem campainha.
- Deslocamento preparatório e falas de preparação ficam no log de diagnóstico,
  fora do intervalo do relatório oficial. Falha/cancelamento nessa fase não
  inicia a prova nem gera PDF oficial de Human.

1. Anuncia **“I'm starting the Human Robot Interaction task.”** ou
   **“I'm starting the assisted Human Robot Interaction task.”**. Após terminar
   a fala, navega diretamente para `Reception` para receber o primeiro convidado.
2. Espera uma observação recente e inequívoca do convidado. Envia ApproachPerson
   usando o nome se reconhecido, ou o track ID apenas para o desconhecido.
   Aguarda a aproximação a 1 m terminar.
3. Diz **“Welcome! I'm Rosie. What's your name?”**. Exemplo de resposta:
   **“Rosie, my name is Oliver.”**. Valida o texto e pede repetição se necessário,
   sem perguntar “Is that correct?”. Um nome divergente de cadastro conhecido
   não sobrescreve o cadastro. Há até duas repetições por informação.
4. Se desconhecido: **“Thank you, Oliver. Please look at me while I remember you.”**,
   RegisterPerson direcionado ao track selecionado e verificação posterior do
   nome em nova observação da Vision. Se conhecido, verifica pelo nome, sem
   recadastrar. A bebida é armazenada na Interaction, não no cadastro facial.
5. **“Nice to meet you, Oliver. What's your favorite drink?”**. Resposta:
   **“Rosie, my favorite drink is milk.”**. Não há lista fechada de bebidas.
6. **“Got it. Welcome, Oliver! Milk is a great choice. I've saved your name and favorite drink.
   Please follow me to the living room.”** Navega até `TvRoom`, usando também a
   orientação salva nesse waypoint. Aguarda sucesso terminal da navegação.
7. Imediatamente ao chegar, diz **“Oliver, please choose the best available seat and sit down.”**
   Não espera reconhecer o convidado novamente, não procura lugar livre e não
   confirma a acomodação pela Vision. Aguarda 5 segundos **depois** da fala.
   Registra a escolha como livre e a acomodação como não verificada.
8. Após o primeiro convidado, diz **“I'll return to human to wait for the second guest.”**
   Navega a `human` e, após a chegada confirmada, diz **“I'm waiting for the second guest.”**
   Ao terminar essa fala, espera
   5 segundos e navega a `Reception`.
   Repete o atendimento e a escolha livre para o segundo convidado, sem campainha.
   Os tempos de espera são internos; não são anunciados pela ROSIE.
9. Com ambos acomodados, chama FocusPerson **uma vez por apresentação**, por nome,
   aguardando o alinhamento terminal: **“Oliver, this is Leon. Their favorite
   drink is coffee.”**, depois **“Leon, this is Oliver. Their favorite drink is
   milk.”**. Não usa o assento salvo para presumir onde cada pessoa está.
10. Após o término da segunda apresentação, ainda em `TvRoom`, diz
    **“The Human Robot Interaction task is complete.”**. Ao terminar a fala,
    encerra a execução e gera o PDF oficial. Não recebe bolsa, não segue o
    anfitrião e não retorna a `human`.

## Pontos e assentos

| Configuração | Padrão | Uso |
| --- | --- | --- |
| Posição inicial da equipe | start | Partida da preparação; não é enviado como destino |
| human.start_location | human | Preparação de 10 s e retorno de 5 s antes do segundo convidado; salvar orientação voltada à entrada |
| human.reception_location | Reception | Recepção direta de cada convidado |
| human.assisted_bag | false | Legado; o comando de início agora determina o modo, independentemente deste parâmetro |
| human.living_room | TvRoom | Atendimento na sala, com visão dos assentos |
As regiões S0/S1/S2 não são usadas neste percurso. Cada convidado escolhe
seu lugar; as apresentações usam reconhecimento por nome e FocusPerson.

Para nomes diferentes, edite uma cópia de
`ros2/interaction_pkg/config/human_params.example.yaml` e informe o caminho por
`ROSIE_HUMAN_PARAMS=/caminho/human.yaml` no comando de launch. Os dois perfis de
microfone respeitam esse arquivo. Não altere o mapeamento no meio de uma execução.
Se uma configuração particular ainda define `human.start_location: StartHuman`,
ela prevalece sobre o padrão `human`; atualize-a para o nome usado no mapa.

## Campainha

A Human não abre janelas de campainha e ignora os eventos do detector.
O suporte compartilhado do YAMNet permanece instalado, mas não é requisito para
iniciar nem avançar esta tarefa. A detecção de fala pelo Silero não foi alterada.

## Interfaces

| Operação | Interface |
| --- | --- |
| Navegar | NavigationRequester / NavigateToLocation existente |
| Aproximar convidado | /rosie/vision/approach_person — ApproachPerson |
| Alinhar apresentações | /rosie/vision/focus_person — FocusPerson |
| Registrar pessoa | /rosie/person/register — RegisterPerson |
| Reconhecimento recente | /rosie/vision/persons — String JSON |
FocusPerson é pontual; não há repetição automática ou foco contínuo.
Não são necessários os servidores de recebimento, Drop, FollowPerson nem
observações SpotStatus para iniciar e concluir este procedimento.

### Compilar os bindings recebidos sem editar outros repositórios

```bash
bash ~/ROSIE/src/home-ROSIE-interaction/tools/build_human_interfaces.sh
cd ~/ROSIE
source install/setup.bash
colcon build --packages-select rosie_interaction --symlink-install
source install/setup.bash
```

O script lê as interfaces da Vision e copia o ZIP da Manipulação para uma área
gerada dentro de build. Compila apenas os bindings em install; não instala nem
inicia servidores de movimento. Não altera fontes de outros integrantes. Caso
um build geral reinstale a versão antiga das interfaces de Manipulação, execute
o script novamente, até o repositório responsável incorporar o DropObject.

## Regras, limites e relatório

- Sem encerramento automático por duração total, por escolha da equipe. O prazo da arbitragem permanece independente.
- Removidos da máquina de estados os cancelamentos por espera de operação (120 s),
  resposta (15 s) e fim de fala (50 s). Os únicos atrasos deliberados são os 10 s
  iniciais, os 5 s para sentar e os 5 s em `human` antes do segundo convidado.
  A tarefa não avança sem a confirmação exigida
  para cada ação. Limites técnicos dos requesters/servidores, como FocusPerson,
  e falhas retornadas pelas actions continuam sendo respeitados.
- Respostas inválidas ainda pedem repetição; o limite de tentativas não é um timeout.
- Uma etapa pendente por vez; resultados antigos não avançam outra execução.
- Falas do procedimento aguardam `speech_finished`, inclusive apresentações e
  conclusão. O PDF é fechado após a fala final.
- Cancelamento aguarda confirmação de parada; resultados antigos não avançam o fluxo.
- A versão atual encerra nas apresentações. Recebimento, transporte e entrega
  da bolsa estão fora do percurso em ambos os modos. Handlers antigos permanecem
  no código, sem transição a partir do procedimento ativo.
- O relatório mantém o nome de cada modo e registra `completion_stage=guest_introductions`
  e `bag_mode=not executed`. Conclusão refere-se a este procedimento reduzido,
  não à execução integral de todos os itens do regulamento.
- O PDF reúne nomes, bebidas, falas e ações confirmadas. Acomodação é registrada
  como não verificada; não atribui pontuação.

Testes automatizados usam ações simuladas; não movimentam o robô.
