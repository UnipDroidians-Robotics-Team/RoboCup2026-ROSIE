# Laundry: entrada e chegada

Este procedimento executa somente a navegação até a lavanderia. O regulamento
local `rulebook.pdf`, §5.4 (páginas 48–50), prevê iniciar fora da arena, entrar
após a abertura da porta e pontua a navegação até a área de lavanderia em 15 pontos.
O procedimento não executa as etapas de manipulação ou dobra de roupas.

Com a Interaction e Navigation iniciadas, posicione a ROSIE em `Start`, fora da
arena e voltada para a porta. Diga **“Rosie, start laundry.”** Também é possível:

```bash
ros2 service call /rosie/interaction/start_laundry std_srvs/srv/Trigger '{}'
```

| Etapa | Action | Fala |
| --- | --- | --- |
| Em `Start`, anunciar e esperar a abertura | `WaitForDoorOpen` em `/rosie/navigation/wait_for_door_open`, sem destino, `timeout_seconds=0`, `require_closed=true` | “The laundry arrival procedure has started. I'm waiting for the entrance door to open.” |
| Após resultado terminal positivo da porta, ir até `Entrance` | `NavigateToLocation` em `/rosie/navigation/navigate_to_location` | Ao chegar: “I've entered the arena. I'm going to the laundry.” |
| Após terminar o anúncio, ir de `Entrance` até `laundry` | `NavigateToLocation` | Ao chegar: “I've arrived at the laundry. The laundry arrival procedure is complete.” |

Os nomes configuráveis no nó `interaction_node` são:

- `laundry.start_location`: `Start` (posição inicial preparada pela equipe).
- `laundry.entrance_location`: `Entrance`.
- `laundry.destination_location`: `laundry`.

Cadastre os destinos com a mesma grafia no mapa. Não iniciar simultaneamente
outro controlador de entrada (`start_gate` ou `go_to_entrance`).

Para cancelar: **“Rosie, stop laundry”**, **“Rosie, stop the task”** ou o serviço
`/rosie/interaction/stop_procedure`. A seleção da tarefa permanece bloqueada até
a confirmação terminal de parada. Uma falha na porta ou navegação encerra o
procedimento com aviso de falha, sem anunciar chegada ao destino. Outros comandos
são descartados durante o percurso, sem fila; a wake word continua obrigatória.
