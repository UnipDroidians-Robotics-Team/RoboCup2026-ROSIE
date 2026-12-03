# Safety Inspection — Start → Entrance → Secure → Exit

Fluxo do §4.4 de `~/ROSIE/rulebook.pdf` (páginas impressas 31–32,
revisão 2026-05-11), com sinais de início/saída do §3.6.8. A Interaction
coordena o percurso; a inspeção e a aprovação são feitas pelo comitê técnico.

## Pontos no mapa e preparação

| Nome exato | Posição / orientação |
|---|---|
| `Start` | Fora da arena, em frente à porta de entrada, com os IR voltados à porta. |
| `Entrance` | Dentro da arena, após atravessar a entrada. |
| `Secure` | Ponto de inspeção definido pela organização. |
| `Exit` | Fora da arena, após atravessar a porta de saída designada. |

`Entrance` substitui o antigo padrão `Entrace`: cadastrar/renomear esse waypoint
no mapa antes do teste. A equipe posiciona e localiza a ROSIE em `Start` antes
de iniciar: a Interaction não envia navegação para `Start` nem altera o AMCL.
O nome `Start` descreve a preparação; sua presença/pose não é verificada por
este executor. A chegada aos outros pontos é confirmada pela Navigation,
dentro das tolerâncias dela, e não por uma medição exata sobre a marca no chão.

Parâmetros do nó: `security_inspection.start_location`, `entrance_location`,
`secure_location` e `exit_location`, com os padrões da tabela. Os quatro nomes
precisam ser distintos e não vazios.

A Navigation e os sensores IR devem estar ativos. A nova action é:

- Nome: `/rosie/navigation/wait_for_door_open`
- Tipo: `rosie_map_interfaces/action/WaitForDoorOpen`
- Goal: `timeout_seconds=0.0`, `require_closed=true`
- Liberação: resultado terminal `SUCCEEDED`, `success=true`, `code=OPEN`.

Este contrato é atendido pelo `door_ir_action` do Bringup. Ele exige ambos os
sensores recentes e sem obstáculo por seu intervalo de estabilidade (padrão
0,5 s). Com `require_closed=true`, precisa observar a porta fechada antes da
abertura. Manter a porta fechada até a espera estar ativa. Feedback `OPEN`,
falta de dados e aceite/cancelamento do goal não autorizam a entrada.
A antiga action de porta da Vision não é usada nesta inspeção.

No comando de inicialização da Navigation, usar `start_gate:=false` e manter
`auto_localization:=false` para este fluxo, preservando os demais parâmetros
do mapa. O `navigation.launch.py` atual tem `start_gate:=true` por padrão:
esse modo lança outro controlador que também manda navegar até a entrada.
A Interaction recusa iniciar a inspeção se encontrar os nós `start_gate` ou
`go_to_entrance` ativos. Não altera o modo do governor nem cancela comandos
de outros módulos. Os sensores IR e o servidor `door_ir_action` continuam
disponíveis com `start_gate:=false`; as proteções de colisão permanecem ativas.
Como esse modo não configura automaticamente a pose de `Start`, a equipe deve
confirmar a localização no mapa antes do teste. A consulta aos nomes dos nós
é uma proteção de início, não um bloqueio contra outro controlador iniciado
posteriormente durante a prova.

**A action de porta é chamada uma única vez, somente em Start → Entrance.**
Ela não é chamada em Entrance → Secure nem em Secure → Exit.

## Ativação e falas

O launch continua o mesmo, com Whisper e Qwen remotos:

```bash
cd ~/ROSIE
source install/setup.bash
ros2 launch rosie_interaction interaction_nuc_emeet.launch.py
```

1. Operador: **“Rosie, start safety inspection.”**
2. ROSIE: **“The safety inspection procedure has started. I'm waiting for the entrance door to open.”**
   Após concluir a fala, inicia a action de observação da porta e permanece parada.
3. O árbitro abre a porta. Ao receber sucesso terminal da action, ROSIE inicia
   a contagem de três minutos e navega até `Entrance`.
4. Após chegada confirmada: **“I've entered the arena. I'm going to the safety inspection point.”**
   Após terminar a fala, navega até `Secure`.
5. Em `Secure`, parada: **“I'm ready for inspection. When you're finished, please say 'Rosie, exit the arena.'”**
   Aguarda a vistoria e o sinal do árbitro. Não declara conclusão nem sai sozinha.
6. Árbitro, quando terminar: **“Rosie, exit the arena.”**
7. ROSIE: **“Thank you. I'm leaving the arena now.”**
   Após concluir a fala, navega até `Exit`, sem outra espera por porta.
8. Após chegada confirmada fora da arena: **“I've left the arena. The safety inspection route is complete.”**
   Encerra após a fala, permanece em `Exit` e exporta o PDF da tarefa.

O comando de voz para a saída precisa ser aprovado pelo comitê. Esta versão
implementa esse sinal; se o comitê definir outro, será necessário integrar a
entrada correspondente antes da prova. O STT exige wake word na mesma fala;
`yes`, `go ahead` e comandos de saída recebidos antes da espera em `Secure`
não autorizam nem ficam em fila para executar depois. O canal ROS de texto é
uma interface interna confiável e recebe o texto já sem wake word.

Aliases de início: `start security inspection`, `start robot inspection`,
`start inspection`. Parada: **“Rosie, stop inspection.”** ou
**“Rosie, stop the task.”**. Não usa Qwen para interpretar esses controles.
Serviços: `/rosie/interaction/start_security_inspection` e
`/rosie/interaction/stop_procedure` (`std_srvs/srv/Trigger`). Iniciar por
serviço também mantém a espera pela porta.

## Segurança, falhas e relatórios

- A prevenção de colisões durante o trajeto continua sob responsabilidade da
  Navigation e das proteções da base. A Interaction utiliza a navegação normal,
  sem comandos diretos de velocidade nem desativação de proteções. A verificação
  do comitê com uma pessoa à frente precisa ser validada fisicamente pela equipe.
- O limite de três minutos conta da confirmação da abertura da porta até a
  conclusão, incluindo deslocamentos, falas e espera pela vistoria/saída. A espera
  preparatória pela porta não consome esse prazo e pode ser cancelada.
- Ao expirar, interrompe a tarefa e solicita cancelamento do deslocamento ativo;
  não autoriza automaticamente a saída. A retirada passa a seguir a instrução
  do comitê. Falta de confirmação de fala por 50 s também interrompe a tarefa.
- Não chega a `Secure` sem confirmar `Entrance`; não declara saída/conclusão sem
  confirmar `Exit`. Falha de navegação interrompe a sequência.
- O cancelamento mantém a tarefa bloqueada até o resultado terminal da operação;
  um aceite do cancelamento não comprova parada. Resultados de execuções antigas
  não avançam uma nova execução.
- O PDF registra a abertura confirmada, chegadas, autorização de saída e resultado.
  `committee_approval=not_assessed` distingue execução do percurso de aprovação
  técnica; a Interaction não certifica a vistoria nem atribui pontuação.

Testes automatizados usam transportes simulados. Não movimentam o robô.
