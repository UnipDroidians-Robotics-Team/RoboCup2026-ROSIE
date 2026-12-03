# ROSIE - etapa 9: auditoria de atendimento Restaurant

Status: implementado e validado somente por testes simulados (sem hardware).

## Propósito

Quando o executor termina um procedimento `Restaurant`, a Interaction salva no
SQLite um **snapshot imutável** dos dados já registrados na máquina de estados.
O PDF `UnipDroidians_Restaurant_<sessao>_<execucao>.pdf` é exportado automaticamente com
os registros daquela execução, somente se houve atividade, e também pelo Service ROS 2
`/rosie/interaction/export_reports` (`std_srvs/srv/Trigger`).

## Dados por execução

- Estado terminal informado pelo executor (`completed`, `partial`, `failed`,
  `cancelled`; `interrupted` ao fechar a Interaction) **separado** do estado efetivo da máquina de estados.
- Nome salvo do bar e motivo de falha, se houver.
- Contagem de itens entregues registrada pela máquina de estados.
- Para cada cliente detectado: identificador, mesa, abordagem confirmada,
  situação, itens do pedido, itens com coleta confirmada e itens cuja entrega
  foi confirmada na mesa. Itens repetidos preservam a multiplicidade.
- Alerta de inconsistência se os itens entregues não correspondem às coletas,
  se as coletas não são subconjunto do pedido ou se o total da FSM diverge.

**Não representa**: comprovante de movimentação física validada em campo,
resultado do árbitro, pontuação obtida, evidência JPEG, verificação visual
independente ou afirmação de que a Manipulação realmente terminou caso o
Result ROS não tenha sido confirmado. Se nenhuma execução ocorreu, nenhum PDF
Restaurant é criado. A existência de um `order` não significa entrega.

## Segurança e compatibilidade

- Não há comandos novos de movimento, novos serviços ou novas Actions.
- Apenas lê os campos do `RestaurantProcedure` na callback terminal.
- Falha ao persistir a auditoria não impede o encerramento da tarefa; erro é
  registrado em log.
- Registros ficam isolados por `session_id` e sobrevivem à reinicialização do
  processo quando o mesmo identificador de sessão é usado.
- Permanece a configuração de segurança da etapa 8: a movimentação real para a
  bandeja fica desligada até a validação do protocolo com João.
- Os relatórios de Actions/Percepções e Reconhecimento de Fala só são gerados
  se contiverem registros. Os relatórios de imagens continuam exigindo JPEG real.

## Testes

```bash
PYTHONPATH=ros2/interaction_pkg python3 -m unittest discover \
  -s ros2/interaction_pkg/test -p 'test_interaction*.py' -q
```

## Pendências separadas

1. João confirmar como `PickObject(object_id=...)` consulta a última posição
   conhecida; não alterar o comportamento de retirada da etapa 8 até isso.
2. Revisar associação e categorias oficiais de evidências com Visão.
3. Validar relatórios e fluxo real no hardware; testes mock não substituem isso.
