# ROSIE Interaction - Etapa 15: evidencias exigidas pelo regulamento

Data: 2026-11-06. Referencia: `Rulebook-2.pdf` do projeto, versao 2026, secoes 6.2 (pp. 35-37) e 6.4 (pp. 41-43), alem da secao 3.3.4 (objetos e categorias).

## Escopo funcional corrigido

1. **Object Recognition:** a foto anotada de ate dez objetos nao e mais rejeitada porque a legenda concatenada (nome + classe + ID) ultrapassou 300 caracteres. O Service ROS 2 permanece inalterado: `SubmitEvidence` com arrays `names`, `classes`, `ids`, imagem JPEG anotada e `evidence_id`.
2. **Rotulos individuais:** cada deteccao e persistida no SQLite com **nome, categoria/classe e ID** e reproduzida no PDF em linha propria, associada ao JPEG recebido. A ordem da lista corresponde a ordem das anotacoes retornadas pela Visao. Sem adivinhar nomes, categorias ou caixas.
3. **Deduplicacao:** reenviar a mesma imagem nao cria novas linhas nem novas imagens. Reutilizar o mesmo ID/JPEG com metadados divergentes e rejeitado.
4. **Personal Recognition:** a foto so pode provar a contagem de varias pessoas se a Visao informar um identificador nao vazio e distinto para **cada** deteccao marcada como `person`, alem do resultado confirmado de `CountPeople` e da igualdade de quantidade.
5. Banco de dados de versoes anteriores segue acessivel: o novo armazenamento estruturado usa uma tabela aditiva, sem apagar ou reescrever os registros anteriores.

## Requisitos que continuam dependendo da Visao/TC

- O JPEG deve **conter de fato as bounding boxes e os rotulos visiveis**, com IDs correspondentes aos arrays fornecidos. O flag `annotated=True` sozinho nao permite verificar graficamente a existencia ou exatidao das caixas; nao afirmamos que essa verificacao ocorreu.
- As categorias oficiais sao escolhidas/divulgadas pelo **Technical Committee na competicao**. O PDF imprime a categoria exata transmitida pela Visao; essa correspondencia com a lista oficial deve ser conferida durante os testes de campo. Nao criamos categorias fixas locais.
- A imagem da multidão deve ter uma caixa por pessoa, e a caixa do operador identificado deve ser reconhecivel; o cumprimento dos criterios visuais e a pontuacao dependem da inspecao real dos arbitros.
- A entrega do PDF em USB e a legibilidade real das anotacoes ainda exigem teste na competicao.

## Testes

A suite completa foi validada em simulacao com 1.320 testes, incluindo 12 testes novos: dez deteccoes extensas; persistencia no SQLite; repeticao e metadados conflitantes; PDF com dez linhas; IDs duplicados ou vazios na evidencia da multidao.

Execucao:

```bash
PYTHONPATH=ros2/interaction_pkg python3 -m unittest discover \
  -s ros2/interaction_pkg/test -p 'test_interaction*.py' -q
```

Nenhum movimento do robo e iniciado por essas mudancas. Nao alterar a Face, Navigation, Manipulation ou a interface ROS 2 de Ricardo.
