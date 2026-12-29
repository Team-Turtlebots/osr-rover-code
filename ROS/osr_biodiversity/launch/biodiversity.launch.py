"""Start the Marpy camera and phone page.

    ros2 launch osr_biodiversity biodiversity.launch.py                       # pick a camera automatically
    ros2 launch osr_biodiversity biodiversity.launch.py camera:=csi           # ribbon camera
    ros2 launch osr_biodiversity biodiversity.launch.py camera:=usb \
        video_device:=/dev/v4l/by-id/usb-046d_HD_Pro_Webcam_C920_XXXX-video-index0
    ros2 launch osr_biodiversity biodiversity.launch.py camera:=test          # a photo file instead

camera:=auto  (default) a USB webcam if one is plugged in, otherwise the ribbon camera.
camera:=csi   camera_ros reads the ribbon-cable camera (Arducam OV5647) through libcamera.
              Needs Raspberry Pi's libcamera and camera_ros built from source: see TTB-Camera.md
              in the repo root.
camera:=usb   usb_cam reads a UVC webcam (e.g. Logitech C920x). With no video_device, the first
              webcam in /dev/v4l/by-id/ is used.
camera:=test  image_publisher repeats test_image (default ~/test_plants/test.jpg)
camera:=none  start only the web page (camera started some other way)

Whatever the source, images arrive on image_topic (default /camera/image_raw),
so switching cameras never changes the web node.

This file is also included by osr_bringup/launch/osr_mod_launch.py, so it runs together
with the driving nodes. An error here would stop the driving too, so camera problems only
print a warning and skip the camera; the page still starts and shows "No camera image".
"""
import glob
import os

from ament_index_python.packages import PackageNotFoundError, get_package_prefix
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, LogInfo, OpaqueFunction
from launch.conditions import IfCondition
from launch.substitutions import (EnvironmentVariable, EqualsSubstitution,
                                  LaunchConfiguration, PathJoinSubstitution)
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue
from launch_ros.substitutions import FindPackageShare


def is_installed(package):
    try:
        get_package_prefix(package)
        return True
    except PackageNotFoundError:
        return False


def find_usb_webcam():
    """The first webcam's stable name, e.g. /dev/v4l/by-id/usb-046d_..._C920_...-video-index0.
    The ribbon camera hardware has no by-id name, so it is never picked here."""
    webcams = sorted(glob.glob('/dev/v4l/by-id/usb-*-video-index0'))
    return webcams[0] if webcams else ''


def warn(text):
    return LogInfo(msg=f'[biodiversity] WARNING: {text} The page will show "No camera image".')


def generate_launch_description():
    image_topic = LaunchConfiguration('image_topic')

    args = [
        DeclareLaunchArgument('camera', default_value='auto',
                              choices=['auto', 'csi', 'usb', 'test', 'none'],
                              description='Image source'),
        DeclareLaunchArgument('image_topic', default_value='/camera/image_raw'),
        # CSI camera settings. 1296x972 is the OV5647's full view at 30 pictures per second.
        DeclareLaunchArgument('csi_width', default_value='1296'),
        DeclareLaunchArgument('csi_height', default_value='972'),
        DeclareLaunchArgument('csi_format', default_value='',
                              description='Pixel format, e.g. BGR888 or XRGB8888. Empty means '
                                          'the camera default. Try another if colors look wrong.'),
        # USB camera settings.
        DeclareLaunchArgument('video_device', default_value='',
                              description='USB camera device. Empty means the first webcam in '
                                          '/dev/v4l/by-id/. On a Pi 5, /dev/video0-7 belong to '
                                          'the CSI camera hardware.'),
        DeclareLaunchArgument('image_width', default_value='1920'),
        DeclareLaunchArgument('image_height', default_value='1080'),
        DeclareLaunchArgument('framerate', default_value='10.0',
                              description='Must be a decimal number, e.g. 10.0'),
        DeclareLaunchArgument('test_image', default_value=PathJoinSubstitution(
            [EnvironmentVariable('HOME'), 'test_plants', 'test.jpg'])),
        DeclareLaunchArgument('port', default_value='8000'),
    ]

    def usb_camera(device):
        if not is_installed('usb_cam'):
            return [warn('usb_cam is not installed (sudo apt install ros-jazzy-usb-cam).')]
        # The /dev/v4l/by-id/... names are links like "../../video0". usb_cam mishandles
        # them (it tries "/dev/../../video0"), so follow the link here and pass the real
        # device, e.g. /dev/video8. It is looked up once, at start: after swapping webcams,
        # restart the launch.
        real_device = os.path.realpath(device)
        if not os.path.exists(real_device):
            return [warn(f'Camera device {device} does not exist. Is the webcam plugged in? '
                         'Run `ls /dev/v4l/by-id/` and copy the name ending in -video-index0.')]
        return [
            LogInfo(msg=f'[biodiversity] Using USB webcam {device} ({real_device})'),
            Node(
                package='usb_cam',
                executable='usb_cam_node_exe',
                name='usb_cam',
                output='screen',
                respawn=True,
                respawn_delay=3.0,
                parameters=[{
                    'video_device': real_device,
                    'image_width': LaunchConfiguration('image_width'),
                    'image_height': LaunchConfiguration('image_height'),
                    'framerate': LaunchConfiguration('framerate'),
                    'pixel_format': 'mjpeg2rgb',
                    'camera_name': 'marpy_camera',
                    'frame_id': 'camera',
                }],
                remappings=[('image_raw', image_topic),
                            ('camera_info', '/camera/camera_info')],
            ),
        ]

    def csi_camera():
        # camera_ros is built from source (TTB-Camera.md), not listed in package.xml: the apt
        # package ros-jazzy-camera-ros would pull in a second libcamera without Pi 5 support.
        if not is_installed('camera_ros'):
            return [warn('camera_ros is not built. See TTB-Camera.md.')]
        # Named 'camera', it publishes /camera/image_raw and /camera/camera_info.
        return [
            LogInfo(msg='[biodiversity] Using the ribbon (CSI) camera'),
            Node(
                package='camera_ros',
                executable='camera_node',
                name='camera',
                output='screen',
                respawn=True,
                respawn_delay=3.0,
                parameters=[{
                    'width': LaunchConfiguration('csi_width'),
                    'height': LaunchConfiguration('csi_height'),
                    # value_type=str keeps an empty format as '' instead of turning it into nothing.
                    'format': ParameterValue(LaunchConfiguration('csi_format'), value_type=str),
                }],
                remappings=[('/camera/image_raw', image_topic)],
            ),
        ]

    def start_camera(context):
        camera = context.perform_substitution(LaunchConfiguration('camera'))
        device = context.perform_substitution(LaunchConfiguration('video_device'))
        if camera in ('auto', 'usb') and not device:
            device = find_usb_webcam()
        if camera == 'auto':
            camera = 'usb' if device else 'csi'
        if camera == 'usb':
            if not device:
                return [warn('camera:=usb, but no webcam was found in /dev/v4l/by-id/. '
                             'Is it plugged in?')]
            return usb_camera(device)
        if camera == 'csi':
            return csi_camera()
        return []      # test and none are handled below

    test_camera = Node(
        package='image_publisher',
        executable='image_publisher_node',
        name='test_camera',
        output='screen',
        arguments=[LaunchConfiguration('test_image')],
        parameters=[{'publish_rate': 5.0}],
        remappings=[('image_raw', image_topic),
                    ('camera_info', '/camera/camera_info')],
        condition=IfCondition(EqualsSubstitution(LaunchConfiguration('camera'), 'test')),
    )

    web = Node(
        package='osr_biodiversity',
        executable='web_node',
        name='biodiversity_web',
        output='screen',
        emulate_tty=True,
        respawn=True,
        respawn_delay=3.0,
        parameters=[
            PathJoinSubstitution([FindPackageShare('osr_biodiversity'), 'config',
                                  'biodiversity_params.yaml']),
            {'image_topic': image_topic, 'port': LaunchConfiguration('port')},
        ],
    )

    return LaunchDescription(args + [OpaqueFunction(function=start_camera), test_camera, web])
