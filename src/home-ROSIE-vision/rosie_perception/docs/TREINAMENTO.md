# Rosie Perception

O nó aceita pesos Ultralytics pelos argumentos `model` e `custom_model`.
O principal é `yolo26l.pt`, com as classes COCO, incluindo `person`; o adicional
é `best.pt`. Os pesos ficam em `rosie_perception/models` e são instalados em
`share/rosie_perception/models`. Nomes simples priorizam os modelos do pacote;
caminhos explícitos permitem usar pesos externos.

```bash
source /opt/ros/humble/setup.bash
source /home/pandora/Rosie/install/setup.bash
ros2 launch rosie_perception perception.launch.py model:=yolo26l.pt
```

## Dataset Roboflow

`train`, `valid`, `test` e `data.yaml` são imagens/anotações para treinamento,
não pesos para inferência. O dataset versão 1 disponível na raiz contém a
classe `monster`. Um detector treinado somente com esse dataset não fornece
a classe `person` necessária ao ReID. A chave Roboflow não é necessária para
usar os dados já baixados.

Validação dos caminhos e treinamento (a partir de `/home/pandora/Rosie`, com
o ambiente Python que contém Ultralytics ativo):

```bash
python3 src/home-ROSIE-vision/rosie_perception/tools/train_roboflow.py --data data.yaml --check
python3 src/home-ROSIE-vision/rosie_perception/tools/train_roboflow.py --data data.yaml --epochs 100 --batch 2 --device 0
```

O treinamento usa `models/yolo26l.pt` do pacote por padrão. Use `--model` com
outro caminho para escolher pesos diferentes. O treinamento usa GPU e pode
exigir reduzir o batch ou usar pesos menores
se faltar memória. Para CPU, use `--device cpu`.
Ao concluir, o script imprime o caminho efetivo de `best.pt`; use esse caminho:

```bash
ros2 launch rosie_perception perception.launch.py custom_model:=/caminho/impresso/weights/best.pt
```

As classes dos pesos são publicadas em `/rosie/vision/detections` e, para
classes diferentes de `person`, em `/rosie/vision/objects`. O serviço
`/rosie/vision/find_object` aceita o nome da classe, por exemplo `monster`.
Use `custom_model` para manter a detecção de pessoas do YOLO26L junto com o modelo
treinado. Nenhum dos dois parâmetros aceita o YAML de dataset.

## Treinamento na nuvem Roboflow

O script `tools/roboflow_cloud.py` usa o SDK oficial para criar uma execução,
consultar seu status e baixar pesos. Não usa a GPU local para treinamento.
A importação faz uma inferência de teste em CPU pelo Ultralytics e só então
salva os pesos; não substitui arquivos existentes nem muda o modelo em uso.
Treinamento e exportação dependem das permissões/créditos da conta.

```bash
cd /home/pandora/Rosie
source .venv/bin/activate
python3 -m pip install -U roboflow
read -rsp 'Chave Roboflow: ' ROBOFLOW_API_KEY
export ROBOFLOW_API_KEY
echo
```

Use o ID exato da arquitetura disponível no Roboflow em `--model-type`.
`recipe` consulta a configuração sem iniciar treinamento; `start` cria um job
e pode consumir créditos. Não use nomes de arquivos como `yolo26l.pt` como ID.

```bash
python3 src/rosie_perception/tools/roboflow_cloud.py recipe --model-type ID_ARQUITETURA
python3 src/rosie_perception/tools/roboflow_cloud.py start --model-type ID_ARQUITETURA --epochs 100
python3 src/rosie_perception/tools/roboflow_cloud.py status --training-id ID_IMPRESSO
python3 src/rosie_perception/tools/roboflow_cloud.py import --training-id ID_IMPRESSO
```

Se houver múltiplos modelos, passe também `--model-id` com o ID listado em
`status`. Não repita `start` para acompanhar o progresso: isso cria outro job.
O arquivo padrão importado é `~/Rosie/models/roboflow/cloud/best.pt`.
Use o comando de launch impresso após a validação para rodar no Rosie.
RF-DETR e outros pesos que não carregam no Ultralytics não são aceitos.
