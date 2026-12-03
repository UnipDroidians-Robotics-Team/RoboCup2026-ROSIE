# Medir a inclinação da RealSense pelo chão

O diagnóstico estima **roll e pitch absolutos de `base_link -> camera_link`**
usando o piso horizontal como referência. A Rosie deve estar parada, apoiada
normalmente em piso plano. A altura atual de 1,09 m não entra no cálculo.
Yaw não pode ser medido por um único plano horizontal e continua inalterado.
Nenhum TF, arquivo URDF, parâmetro da câmera ou comando de movimento é publicado.

## Executar na Pandora

Mantenha uma única instância do driver RealSense, com profundidade alinhada à
cor e publicação dos TFs internos. Se o launch habitual de percepção já está
executando, a câmera deve estar pronta: não inicie outro driver. A ferramenta
não precisa de YOLO, SLAM, Nav2, NUC ou `robot_state_publisher` para medir.

Se a câmera estiver desligada, inicie somente o driver em outro terminal:

```bash
source /opt/ros/humble/setup.bash
ros2 launch realsense2_camera rs_launch.py align_depth.enable:=true
```

Em um terminal da sessão gráfica da Pandora, usando o mesmo `ROS_DOMAIN_ID`
do driver, execute:

```bash
cd /home/pandora/Rosie
source /opt/ros/humble/setup.bash
source install/setup.bash
.venv/bin/python src/rosie_perception/rosie_perception/calibrate_camera_tilt.py
```

A janela usa Tk/Pillow, já disponíveis na `.venv`, pois o OpenCV deste ambiente
não tem suporte a janelas. Não é necessário instalar outro OpenCV.

1. Na imagem RGB, arraste um retângulo **inteiramente sobre o chão visível**.
   Escolha uma área ampla, com pontos próximos e distantes, sem pés, rodapés,
   paredes, tapetes espessos, mesas ou reflexos fortes. O programa mede o plano
   escolhido pelo operador; uma mesa plana pode passar pelas verificações.
2. Pressione **Enter** ou clique em **Medir região selecionada**.
3. Mantenha câmera e robô imóveis por aproximadamente 6–10 segundos.
   Pontos verdes sustentam o plano; vermelhos foram descartados.
4. A janela fecha ao concluir; o resultado permanece no terminal.
   Se houver rejeição persistente, feche e execute novamente com outra região.
5. Repita com outra região do chão. Resultados coerentes entre regiões ajudam
   a confirmar a medição; não aplique um ângulo se os resultados divergirem.

## Interpretar

- `pitch_deg` / `pitch_rad`: ângulo para cima/baixo. Negativo aponta para cima.
- `roll_deg` / `roll_rad`: inclinação lateral. O piso não informa yaw.
- `pitch_spread_deg` / `roll_spread_deg`: intervalo entre percentis 5 e 95 das
  medições. Mede repetibilidade, não garante exatidão absoluta.
- `rms_m`: dispersão dos pontos em torno do plano, em metros.
- `inlier_fraction`: fração da região compatível com o plano.

Exemplo **ilustrativo**, não medição da Rosie: `pitch_deg=-8` corresponde a
`pitch_rad=-0.139626`. O resultado já é o ângulo absoluto; não se soma aos 3°
antigos do URDF. A conversão usa apenas o TF interno do driver entre o
referencial óptico e `camera_link`, sem usar o TF de montagem incorreto.

Não há aplicação automática. Confira os resultados antes de alterar o
`rpy` de `base_link_to_camera` no NUC. Mantenha `xyz` e yaw atuais e valide a
nuvem de lado no RViz depois: o chão deve ficar horizontal; o deslocamento
vertical será tratado na etapa de altura. O desenho da cabeça não é referência
para este cálculo.

## Limites e diagnóstico

- Exige pelo menos 150 pontos válidos, entre 0,3 e 5 m, e uma região com
  extensão aproximada de pelo menos 40 × 25 cm nas direções do plano.
- Ajuste robusto com RANSAC, pelo menos 80% de pontos do mesmo plano e RMS
  de até 1,5 cm. Exige 30 frames válidos por padrão; imagens repetidas não contam.
- Rejeita variação angular excessiva e planos incompatíveis com até 45° de
  pitch e 20° de roll. Esses limites não substituem selecionar o chão correto.
- RGB e profundidade devem ter mesmo tamanho/frame e timestamps separados
  por até 0,1 s. Profundidade deve ter idade de até 0,75 s.
- Uma faixa muito estreita de piso, movimento, falta de retorno, rampas ou
  erro sistemático de profundidade podem prejudicar a estimativa.
- Se o piso não aparecer com a câmera na montagem desejada, esse procedimento
  não consegue medi-la pelo chão. Não incline a câmera temporariamente para
  obter uma medição que depois seria aplicada a outra posição física.
- `--camera-frame`, `--color-topic`, `--depth-topic` e `--info-topic` permitem
  adaptar os nomes quando o driver usar outro namespace/frame.

Sem interface gráfica, informe um retângulo previamente identificado no RGB,
em pixels da imagem original, com `--no-display --roi X Y LARGURA ALTURA`.
Não use uma região arbitrária só para obter um resultado.

## Testes sem câmera real

```bash
.venv/bin/python -B -m unittest discover -s src/rosie_perception/test -p test_floor_calibration.py -v
ROS_DOMAIN_ID=89 ROS_LOCALHOST_ONLY=1 ROS_LOG_DIR=/tmp/rosie_tilt_probe_logs \
  .venv/bin/python -B src/rosie_perception/test/probe_camera_tilt_ros.py
```

O probe usa imagens e TFs sintéticos, sem driver, navegação ou movimento.
