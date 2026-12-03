#!/usr/bin/env python3
"""Start Roboflow cloud training and import Ultralytics-compatible weights."""
import argparse
import json
import os
from pathlib import Path
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('recipe', 'start', 'status', 'import'))
    parser.add_argument('--workspace', default='ricardo-majuste')
    parser.add_argument('--project', default='rosie-vision-train')
    parser.add_argument('--version', type=int, default=1)
    parser.add_argument('--model-type', help='Exact Roboflow training architecture ID')
    parser.add_argument('--training-id')
    parser.add_argument('--model-id', help='Required when a run produces multiple models')
    parser.add_argument('--epochs', type=int, default=100)
    parser.add_argument('--output', type=Path,
                        default=Path.home() / 'Rosie/models/roboflow/cloud/best.pt')
    args = parser.parse_args()
    if args.action in ('recipe', 'start') and not args.model_type:
        parser.error('--model-type obrigatório: use o ID da arquitetura YOLO disponível na conta.')
    if args.action in ('status', 'import') and not args.training_id:
        parser.error('--training-id obrigatório; use o ID impresso pelo comando start.')
    key = os.environ.get('ROBOFLOW_API_KEY')
    if not key:
        parser.error('Defina ROBOFLOW_API_KEY no terminal; não coloque a chave no código.')
    from roboflow import Roboflow
    version = Roboflow(api_key=key).workspace(args.workspace).project(args.project).version(args.version)
    if not hasattr(version, 'create_training'):
        parser.error('Atualize o SDK: python3 -m pip install -U roboflow')
    if args.action == 'recipe':
        print(json.dumps(version.describe_train_recipe(args.model_type), indent=2))
        return
    if args.action == 'start':
        # Validate architecture before creating a cloud job; no silent fallback.
        version.describe_train_recipe(args.model_type)
        training = version.create_training(model_type=args.model_type, epochs=args.epochs)
        print(f'Training ID: {training.training_id}\nStatus: {training.status}')
        print('Guarde o ID; consulte status antes de importar. Não repita start para acompanhar.')
        return
    from roboflow.core.training import Training
    training = Training(key, args.workspace, args.project, args.version,
                        {'trainingId': args.training_id}).refresh()
    print(f'Training ID: {training.training_id}\nStatus: {training.status}')
    if args.action == 'status':
        for model in training.models:
            print(f'Model ID: {model.model_id}; arquitetura: {model.model_type}')
        return
    if str(training.status).lower() not in ('finished', 'completed', 'complete', 'success', 'succeeded'):
        parser.error('Treinamento ainda não concluído com sucesso; consulte status mais tarde.')
    models = training.models
    if args.model_id:
        models = [model for model in models if model.model_id == args.model_id]
    if len(models) != 1:
        parser.error('Selecione um --model-id listado por status; nenhum modelo único encontrado.')
    output = args.output.expanduser().resolve()
    if output.exists():
        parser.error(f'Arquivo já existe: {output}. Escolha outro --output.')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        downloaded = Path(models[0].download(format='pt', location=directory))
        from ultralytics import YOLO
        import numpy as np
        model = YOLO(str(downloaded))
        if model.task != 'detect':
            parser.error('Os pesos não são de detecção; incompatíveis com rosie_perception.')
        model.predict(np.zeros((320, 320, 3), dtype=np.uint8), device='cpu', verbose=False)
        print(f'Pesos validados; classes: {model.names}')
        downloaded.rename(output)
    print(f'Importado: {output}')
    print(f'ros2 launch rosie_perception perception.launch.py custom_model:={output}')


if __name__ == '__main__':
    main()
