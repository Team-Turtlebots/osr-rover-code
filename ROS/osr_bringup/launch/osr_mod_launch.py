import os

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription, LogInfo
from launch.conditions import IfCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from ament_index_python.packages import PackageNotFoundError, get_package_share_directory


def generate_launch_description():

    roboclaw_params = os.path.join(
        get_package_share_directory('osr_bringup'),
        'config',
        'roboclaw_params.yaml'
    )
    osr_params = os.path.join(
        get_package_share_directory('osr_bringup'),
        'config',
        'osr_params.yaml'
    )
    pca_params = os.path.join(
        get_package_share_directory('osr_bringup'),
        'config',
        'pca9685_params.yaml'
    )

    ld = LaunchDescription()
    
    ld.add_action(
        Node(
            package='osr_control',
            executable='roboclaw_wrapper',
            name='roboclaw_wrapper',
            output='screen',
            emulate_tty=True,
            respawn=True,
            parameters=[roboclaw_params, {
                'device': '/dev/serial1',
                # 7 instead of 8 for the Ryobi ONE+ 18V battery, so the 12V drive motors
                # aren't overvolted. See setup/ryobi_18v_battery.md.
                'velocity_qpps_to_duty_factor': 7,
            }]
        )
    )
    ld.add_action(
        DeclareLaunchArgument('enable_odometry', default_value='false')
    )
    ld.add_action(
        DeclareLaunchArgument('publish_transform', default_value='false')
    )
    pca_9685_interface_node = Node(
        package='osr_control',
        executable='pca9685_interface',
        name='pca9685_interface',
        output='screen',
        emulate_tty=True,
        respawn=True,
        parameters=[pca_params]
    )

    servo_control_node = Node(
        package='osr_control',
        executable='servo_control',
        name='servo_wrapper',
        output='screen',
        emulate_tty=True,
        respawn=True,
        parameters=[{'centered_pulse_widths': [148, 158, 157, 143]}]
    )

    ld.add_action(pca_9685_interface_node)
    ld.add_action(servo_control_node)

    ld.add_action(
        Node(
            package='osr_control',
            executable='rover',
            name='rover',
            output='screen',
            emulate_tty=True,
            respawn=True,
            parameters=[osr_params,
                        {'enable_odometry': LaunchConfiguration('enable_odometry')},
                        {'publish_transform': LaunchConfiguration('publish_transform')}]
        )
    )

    ld.add_action(
        Node(
            package='teleop_twist_joy',
            executable='teleop_node',
            name='teleop_twist_joy',
            output='screen',
            emulate_tty=True,
            respawn=True,
            parameters=[
                {"scale_linear.x": 0.4},  # scale to apply to drive speed, in m/s: drive_motor_rpm * 2pi / 60 * wheel radius * slowdown_factor
                {"axis_linear.x": 1},
                {"axis_angular.yaw": 2},  # which joystick axis to use for driving
                {"axis_angular.pitch": 0},  # axis to use for in-place rotation
                {"scale_angular.yaw": 1.25},  # scale to apply to angular speed, in rad/s: scale_linear / min_radius(=0.45m)
                {"scale_angular.pitch": 1.0},  # rotate-in-place speed in rad/s. Stock 0.25 gave the motors only ~3% power with the Ryobi duty factor, too little to move
                {"scale_angular_turbo.yaw": 2.5},  # scale to apply to angular speed, in rad/s: scale_linear_turbo / min_radius
                {"scale_linear_turbo.x": 0.8},  # scale to apply to linear speed, in m/s
                # {"enable_button": 4},  # which button to press to enable movement
                {"enable_button": 7},  # which button to press to enable movement
                # {"enable_turbo_button": 5}  # -1 to disable turbo
                {"enable_turbo_button": 4}  # -1 to disable turbo
            ],
            remappings=[
                ('/cmd_vel', '/cmd_vel_intuitive')
            ]
        )
    )
    ld.add_action(
        Node(
            package='joy',
            executable='joy_node',
            name='joy',
            output='screen',
            emulate_tty=True,
            respawn=True,
            parameters=[
                {"autorepeat_rate": 5.0},
                {"deadzone": 0.1},  # stock 0.05. Small stick tilts count as 0, so a slight forward tilt doesn't cancel spin-in-place
                {"device_id": 0},  # This might be different on your computer. Run `ls -l /dev/input/event*`. If you have event1, put 1.
            ]        
        )
    )

    # Marpy biodiversity: camera + phone page at http://TurtleBots.local:8000
    # (see ROS/osr_biodiversity/README.md). Camera problems only print a warning, so they
    # can't stop the driving. Turn it off for one run with enable_biodiversity:=false, or
    # pick a camera with biodiversity_camera:=csi / usb / auto.
    ld.add_action(DeclareLaunchArgument('enable_biodiversity', default_value='true'))
    ld.add_action(DeclareLaunchArgument('biodiversity_camera', default_value='auto'))
    try:
        biodiversity_launch = os.path.join(
            get_package_share_directory('osr_biodiversity'), 'launch', 'biodiversity.launch.py')
    except PackageNotFoundError:
        ld.add_action(LogInfo(msg='osr_biodiversity is not built, so the camera page is off. '
                                  'Build it with colcon to turn it on.'))
    else:
        ld.add_action(IncludeLaunchDescription(
            PythonLaunchDescriptionSource(biodiversity_launch),
            launch_arguments={'camera': LaunchConfiguration('biodiversity_camera')}.items(),
            condition=IfCondition(LaunchConfiguration('enable_biodiversity')),
        ))

   # ld.add_action(
   #     Node(
   #         package='osr_control',
   #         executable='ina260',
   #         name='ina260_node',
   #         output='screen',
   #         emulate_tty=True,
   #         parameters=[
   #             {"publish_rate": 1.0},
   #             {"sensor_address": "0x45"},
   #         ]        
   #     )
   # )
    # ld.add_action(
    #     Node(
    #         package='osr_control',
    #         executable='joy_extras',
    #         output='screen',
    #         emulate_tty=True,
    #         parameters=[
    #             {"duty_button_index": 1}  # which button toggles duty mode on/off
    #         ]
    #     )
    # )

    return ld
