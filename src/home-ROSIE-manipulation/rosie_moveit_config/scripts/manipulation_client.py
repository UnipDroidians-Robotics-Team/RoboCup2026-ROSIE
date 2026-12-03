#!/usr/bin/env python3
"""Manda um pedido para o braco e mostra o andamento.

Serve para testar pelo terminal e de exemplo para o modulo de interacao (IA).
pick_object e place_object usam as acoes /rosie/manipulation/<nome>; o resto
usa /rosie/manipulation:

  ros2 run rosie_moveit_config manipulation_client.py pick_object bottle
  ros2 run rosie_moveit_config manipulation_client.py pick_object --id 5
  ros2 run rosie_moveit_config manipulation_client.py place_object          # na mesa
  ros2 run rosie_moveit_config manipulation_client.py receive_bag           # bolsa da mao da pessoa
  ros2 run rosie_moveit_config manipulation_client.py place_bag             # bolsa no chao, ao lado
  ros2 run rosie_moveit_config manipulation_client.py drop_object           # solta no chao na frente (direita)
  ros2 run rosie_moveit_config manipulation_client.py pick bottle
  ros2 run rosie_moveit_config manipulation_client.py pick bottle --id 5   # track_id da visao
  ros2 run rosie_moveit_config manipulation_client.py place
  ros2 run rosie_moveit_config manipulation_client.py open
  ros2 run rosie_moveit_config manipulation_client.py home
  ros2 run rosie_moveit_config manipulation_client.py pick cup --no-drive

No Gazebo, acrescente --ros-args -p use_sim_time:=true.
Ctrl+C cancela o pedido.
"""
import argparse
import sys

import rclpy
from rclpy.action import ActionClient
from rclpy.node import Node
from rclpy.signals import SignalHandlerOptions
from rosie_manipulation_interfaces.action import DropObject, ManipulationTask, PickObject, PlaceObject


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', help='pick_object, place_object, drop_object, receive_bag, place_bag, pick, place, '
                                        'open, close, home ou carry')
    parser.add_argument('object', nargs='?', default='',
                        help='classe do YOLO (pick, pick_object) ou table (place_object)')
    parser.add_argument('--id', type=int, default=0, help='track_id da visao (so para pegar)')
    parser.add_argument('--no-drive', action='store_true', help='a base nao anda')
    args = parser.parse_args(rclpy.utilities.remove_ros_args(sys.argv)[1:])

    # sem o tratador de Ctrl+C do rclpy: o Ctrl+C vira KeyboardInterrupt e
    # o no continua vivo para mandar o cancelamento
    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
    node = Node('manipulation_client')
    drive = not args.no_drive
    if args.command == 'pick_object':
        action, name = PickObject, '/rosie/manipulation/pick_object'
        goal = PickObject.Goal(object_name=args.object, object_id=args.id, allow_base_motion=drive)
    elif args.command == 'place_object':
        action, name = PlaceObject, '/rosie/manipulation/place_object'
        goal = PlaceObject.Goal(target=args.object or 'table', allow_base_motion=drive)
    elif args.command == 'drop_object':
        action, name = DropObject, '/rosie/manipulation/drop_object'
        goal = DropObject.Goal()
    else:
        action, name = ManipulationTask, '/rosie/manipulation'
        goal = ManipulationTask.Goal(
            command=args.command, object=args.object, object_id=args.id, allow_base_motion=drive)
    client = ActionClient(node, action, name)
    if not client.wait_for_server(timeout_sec=10.0):
        node.get_logger().error(f'{name} nao respondeu (o manipulation_server esta rodando?)')
        sys.exit(1)

    def on_feedback(msg):
        fb = msg.feedback
        # pick_object: objeto escolhido pela visao, depois que ela acha
        seen = ''
        if getattr(fb, 'object_name', ''):
            seen = f' [objeto: {fb.object_name}' + (f' #{fb.object_id}' if fb.object_id else '') + ']'
        node.get_logger().info(f'[{fb.stage}] {fb.message}{seen}')

    future = client.send_goal_async(goal, feedback_callback=on_feedback)
    rclpy.spin_until_future_complete(node, future)
    handle = future.result()
    if not handle.accepted:
        node.get_logger().error('RECUSADO: o braco ja esta executando outro pedido')
        node.destroy_node()
        rclpy.shutdown()
        sys.exit(1)
    result_future = handle.get_result_async()
    try:
        rclpy.spin_until_future_complete(node, result_future)
    except KeyboardInterrupt:
        node.get_logger().warn('cancelando...')
        rclpy.spin_until_future_complete(node, handle.cancel_goal_async())
        rclpy.spin_until_future_complete(node, result_future)

    result = result_future.result().result
    if hasattr(result, 'object_name'):  # pick_object e place_object
        object_id = getattr(result, 'object_id', 0)
        node.get_logger().info(f'objeto: "{result.object_name}"' + (f' #{object_id}' if object_id else ''))
    if result.success:
        node.get_logger().info(f'OK: {result.message} | na garra: "{result.holding}"')
    else:
        node.get_logger().error(f'FALHOU ({result.error_code}): {result.message} | na garra: "{result.holding}"')
    node.destroy_node()
    rclpy.shutdown()
    sys.exit(0 if result.success else 1)


if __name__ == '__main__':
    main()
