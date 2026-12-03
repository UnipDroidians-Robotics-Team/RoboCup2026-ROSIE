# ROSIE Interaction — validação no NUC sem interfaces externas (branch de testes)

**Referência:** `test/interaction-field-validation`, commit-base `a8366a6` (PR #10 já integrado na `main`).

## Objetivo

Iniciar a Interaction no NUC (`$HOME/ROSIE`) enquanto os repositórios e servidores
ROS 2 de Navigation, Vision e Manipulation ainda não estão completamente integrados.
Isso **não** simula servidores, não muda tipos de mensagens, não habilita movimentos
e não homologa as provas. Os modelos Qwen3, Whisper e Piper são configurados à parte.

## Auditoria do snapshot enviado pelo NUC

- `navigation_request.py`: importava `rosie_map_interfaces.action.NavigateToLocation`
  incondicionalmente. Na versão `a7ad26b` do repositório `home-ROSIE-navigation`
  presente no NUC, `rosie_map_interfaces` inclui mensagens e serviços, mas **não**
  define `NavigateToLocation.action`. O import impedia a inicialização da Interaction.
- **Navigation:** o cliente `NavigateToLocation` agora é criado somente se o tipo
  estiver disponível. Ausência do tipo, falha de criação do cliente, ausência de
  servidor, erro de descoberta e falha de construção do Goal retornam falha sem
  deixar Action ativa ou anunciar sucesso. Endpoint e estrutura do Goal preservados.
- **Nav2 Spin:** o nó principal já tenta importar `SpinRequester` sob proteção
  `ImportError`. Se `nav2_msgs.action.Spin` não estiver instalado, o giro fica
  indisponível e a Interaction continua. Um servidor `/spin` desligado já é
  tratado por `wait_for_server`. A Action continua obrigatória para o giro real.
- **Vision:** `FollowPerson`, `StopFollowing`, `RegisterPerson`, `FindObject`,
  `ApproachRaisedHand`, `CountPeople` e `CountObject` já são importados com
  proteção `ImportError`; clientes indisponíveis permanecem `None` e as solicitações
  retornam falha. Following requer tanto FollowPerson quanto StopFollowing.
- **Manipulation:** `PickObject`, `PlaceObject`, `PickAndPlace` e
  `PickAndPlaceMany` já são importados individualmente com proteção. Cada cliente
  ausente permanece `None` e não executa comandos.
- **Restaurant / localização:** `AddLocation` e TF são carregados durante a
  criação do registrador, sob `try/except`; em caso de ausência, o código usa
  `UnavailableBarLocation`, que rejeita cadastros sem inventar coordenadas.
- **Evidências:** `SubmitEvidence` já possui proteção `ImportError`; o Service
  remoto de evidência não é criado quando o pacote não está disponível.

## Testes simulados deste patch

Os testes novos exercitam a ausência completa ou parcial de interfaces, ausência
ou falha de descoberta do servidor, falhas de criação do cliente/Goal e o estado
inativo após uma recusa. Além disso, confirmam que os módulos de Visão e
Manipulação não criam clientes quando seus tipos não estão disponíveis.

**Os testes automatizados não validam integração física nem ROS 2 Humble real.**
Após aplicar, repetir a suíte no NUC e o build do workspace.

## Operação no NUC (após aplicação e build)

Em um terminal Bash em que `/opt/ros/humble/setup.bash` já é carregado:

```bash
cd "$HOME/ROSIE"
source install/setup.bash  # permanece manual por decisão da equipe
ros2 launch rosie_interaction interaction.launch.py
```

É esperado receber avisos sobre dependências externas indisponíveis. O nó
principal deve permanecer ativo. Testar conversa por voz e consultas sem
movimento; pedidos de Navegação/Manipulação/Visão sem servidores devem ser
recusados, nunca aceitos como bem-sucedidos.

Para conferir os nós e serviços a partir de outro terminal, carregar o mesmo
`source install/setup.bash` e executar:

```bash
ros2 node list
ros2 service list | grep /rosie/interaction/
```

### Integração posterior

O retorno de `NavigateToLocation` depende de **um contrato real com Ricardo**:
ela não está presente no pacote de Navegação enviado nesta auditoria. Instalar
somente `rosie_map_interfaces` na sua versão atual não adicionará essa Action.
Não criar Action fictícia neste repositório. Quando as dependências faltantes
forem instaladas/compiladas e o ambiente atualizado, **reiniciar** o nó
Interaction para carregar os novos tipos Python. Servidores ausentes podem
passar a ficar disponíveis sem mudar os imports, mas nunca há conclusão
antecipada sem resultado terminal válido.

O marco teórico `interaction-theory-rc1` e a `main` permanecem intocados.
