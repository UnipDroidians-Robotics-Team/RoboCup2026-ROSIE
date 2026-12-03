# ROSIE — Restaurant etapa 7: bandeja fixa até mesa do cliente

Checkpoint de implementação simulada em 06/11/2026. Desenvolvido sobre a etapa 6 (bandeja fixa + repetição global), 1.121 testes aprovados.

## Decisões mantidas

- Bandeja **fixa** ao corpo, sem tentar o bônus de bandeja destacável.
- Até **três unidades** de produtos, inclusive produtos repetidos, transportadas numa viagem, se a capacidade física permitir.
- **Entrega obrigatória sobre a mesa do cliente**; não basta entregar na mão do cliente ou deixá-lo retirar da bandeja.
- A ROSIE registra a pose `restaurant_table_N` no mapa e a utiliza no retorno; não usa coordenadas da câmera como destino de navegação.
- Nenhuma etapa marca sucesso só por aceitar um Goal. Precisamos do `Result` terminal apropriado.
- A segurança exige que uma bandeja possivelmente carregada impeça liberar a prova, e que cancelamentos durante a navegação solicitem parar a base.

## Fluxo agora simulado

1. Confirmar que cada produto solicitado foi colocado na bandeja com resultado explícito (`destination="robot_tray"`, `placement_confirmed=True` e `holding=""`).
2. Confirmar que **todos** os itens do pedido estão carregados e não há manipulação pendente.
3. Anunciar a volta à mesa, aguardar conclusão do TTS e iniciar `NavigateToLocation` com o nome `restaurant_table_N`.
4. Aguardar `Result` bem-sucedido da navegação antes de solicitar o descarregamento.
5. Solicitar um item por vez para o adaptador futuro `transfer_to_customer_table(item, on_finished=...)`.
6. Exigir um resultado por unidade: `outcome="succeeded"`, `success=True`, `placement_confirmed=True`, `item_name` correto, `destination="customer_table"`, `holding=""`.
7. Contabilizar entregas verificadas; só concluir quando toda a lista (incluindo repetições) estiver sobre a mesa.
8. Se houver outro cliente (limite previsto no procedimento: dois), voltar à espera do gesto somente após concluir a fala de encerramento do primeiro atendimento.

## Contrato futuro do adaptador do João (NÃO EXISTE na integração atual)

A Interaction **não inventa** nomes de Actions/Services. Para a bandeja fixa, o time deve disponibilizar operações efetivas equivalentes a:

```python
tray_adapter.transfer_to_tray(product_name, on_finished=callback)
tray_adapter.transfer_to_customer_table(product_name, on_finished=callback)
tray_adapter.is_active()
tray_adapter.cancel_current()
```

O callback do adaptador precisa trazer `outcome` terminal e um `receipt` validado pelo hardware. O `receipt` deve conter o item exato, destino final, confirmação explícita da colocação e estado da garra. É preciso confirmar como o adaptador resolve detecção, alcance, espaços livres da bandeja, estabilidade e colocação na mesa.

**Não substitua** `robot_tray` por `table` ou `person` em `PlaceObject`: esses alvos não equivalem à bandeja fixa. O serviço/Action ROS real e o mapeamento dos campos ainda dependem de validação com João.

## Proteções e limitação

- `tray_loading_enabled=False`, `tray_delivery_enabled=False` e `tray_transfer=None` permanecem explicitamente definidos no nó real. A nova sequência só executa em testes com adaptadores falsos; **não envia movimento novo ao braço**.
- Quando uma carga está potencialmente a bordo e algum comando falha, o estado vira `manual_recovery`. O controle global continua bloqueado até inspeção e recuperação segura.
- O código de navegação e o mecanismo de reporte são existentes; nenhum teste simulado comprova autonomia, física, tração, estabilidade dos produtos ou conexão com a interface do João.
- Validações físicas futuras devem garantir que a bandeja não interfere no deslocamento, no alcance/manobra do braço e na segurança de pessoas próximas.

## Próximos passos

1. Confirmar com João a Action/Service de **bar → bandeja** e **bandeja → mesa** com nomes, tipos, campos e resultados reais; validar biomecânica, ocupação da bandeja e capacidade.
2. Implementar o adaptador ROS 2 autorizado, inicialmente desabilitado, e testar a interface no hardware.
3. Validar física de retorno com bandeja cheia e colocar cada item **na mesa**.
4. Completar evidências e PDFs finais do Restaurant e casos de conclusão parcial.
5. Atualizar o checklist, push privado e PR apenas ao término da revisão.
