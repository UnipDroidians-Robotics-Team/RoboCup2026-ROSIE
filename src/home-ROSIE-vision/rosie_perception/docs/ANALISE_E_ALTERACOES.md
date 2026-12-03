# Análise da base e registro de alterações

A inspeção antecedeu as alterações. Base: pacotes disponíveis em
`/home/pandora/Rosie/src`; o ZIP nominal mencionado na solicitação não estava
presente. Havia `bkup.zip`, não assumido como sendo a mesma versão.

## Fluxo original confirmado

`perception_node.py` tinha 1015 linhas. RGB → uma chamada YOLO.track, modelo
`yolo26l.pt`, todas as classes → ByteTrack → ROI superior das pessoas →
InsightFace buffalo_s sob demanda → comparação top-5 com NPZ → evidências
consecutivas → lock de identidade → três publicações JSON e imagem opcional.
Profundidade alinhada usa último frame recente e CameraInfo; não há TF2.
Na base original havia serviços RegisterPerson e FindObject e comandos textuais.
O `rosie_perception` atual recebe comandos somente por actions e serviços; consulte
o [README atual](../README.md).

Dependências efetivas: ROS Humble/rclpy/cv_bridge/sensor_msgs/std_msgs,
Ultralytics/PyTorch, NumPy/OpenCV, InsightFace/ONNX Runtime, RealSense no launch,
rosie_vision_interfaces nos serviços. O modelo OSNet no diretório models não era usado.
Não foi introduzida dependência de ReID corporal ou outro tracker.

## Problemas e correções

| Problema encontrado | Correção |
|---|---|
| candidate_hits crescia após recusa de lock | Orçamento separado de evidência, único RecognitionCycle, reserva antes da rede, máximo 4 |
| Desconhecido/ambiguidade não esgotava tentativas | Toda execução real conta; quarto resultado fecha mesmo sem lock |
| Não havia cooldown/reset completo | Política configurada por frames; reset de geração, contador, candidato, hits e histórico |
| Maior rosto escolhido mesmo com vizinho no recorte | Exige rosto único, qualidade, landmarks e posição; rejeita sobreposição corporal |
| Track confirmado nunca era revalidado | Revalidação periódica e imediata após incerteza |
| Nome preso ao ID mesmo durante cruzamentos | Gates de movimento, profundidade, sobreposição e lacunas; estado incerto oculta nome |
| Claim incerto de outro track bloqueava correção facial | Confirmação facial pode liberar claim incerto; nunca handoff por proximidade |
| Cadastro podia anexar outro rosto ao mesmo nome | Validação antes de concatenar amostras, contra perfil existente e outros nomes |
| Slug/ID duplicado podia sobrescrever cadastro | Recusa de colisão de diretório e de IDs duplicados no carregamento |
| Escrita direta sujeita a arquivo parcial | Temporários + replace; ID/nome também no NPZ |
| Escrita da coleta ocorria no callback de imagem | Worker apenas de disco e timer de conclusão; serviço síncrono preservado |
| Profundidade de dimensões erradas/intrínsecos inválidos | Encoding/dimensões/idade/valores finitos e CameraInfo compatível |
| Fila de imagens e sem limite de frequência | Sensor KEEP_LAST=1 e limite configurável de processamento |
| Lógica concentrada em um arquivo | Módulos no mesmo processo; imagens compartilhadas, uma inferência YOLO |
| Serviços visuais e de mapas no mesmo pacote | Sete contratos movidos para rosie_map_interfaces e consumidores atualizados |

Não se atribuiu causalidade de switches ao ByteTrack sem vídeo rotulado. Seu YAML
foi inspecionado, mantido e é selecionado pelo launch. O filtro conf=0.50 do detector
limita a etapa low-score do tracker; tuning deve medir recall/falsos positivos.
O parâmetro `quantize` do Ultralytics foi preservado após verificar a versão local
8.4.173: trocar por half emitia depreciação no smoke. Não houve troca de modelo.

## Arquivos

Criados em rosie_perception: scripts/{helpers,camera,objects,registry,registration,
identity,recognition,continuity,face_backend}.py; test/{test_perception,smoke_ros,
probe_realsense}.py; docs/{ANALISE_E_ALTERACOES,VALIDACAO}.md.

Alterados: rosie_perception/rosie_perception/perception_node.py, config/perception.yaml,
CMakeLists.txt, package.xml, README.md; rosie_vision_interfaces/{CMakeLists.txt,package.xml};
rosie_map_manager/package.xml e rosie_map_manager/{map_manager_node,navigator_node}.py;
rosie_ai_agent/package.xml, rosie_ai_agent/agent_node.py,
test/{test_dispatch,test_navigation_integration}.py.

Movidos sem alterar os campos: rosie_vision_interfaces/srv/{SaveMap,AddLocation,BeginRegion,
SetRegionGoal,ResolveLocation,GetSemanticContext,ClassifyPoint}.srv →
rosie_map_interfaces/srv/. Criados CMakeLists.txt e package.xml desse pacote.

A documentação anterior de treinamento passou a docs/TREINAMENTO.md.
Preservados os serviços RegisterPerson/FindObject, launch/perception.launch.py,
config/bytetrack_rosie.yaml, scripts de treinamento/Roboflow e modelo OSNet inativo.
Nenhuma funcionalidade de mapa/navegação foi removida.

O arquivo MANIFEST.sha256 da entrega enumera todos os fontes incluídos com hashes.
O ZIP exclui caches, logs antigos, .git, ambientes Python e cadastros pessoais.
