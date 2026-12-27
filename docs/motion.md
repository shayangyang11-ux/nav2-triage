# 运动接口接入指南 · motion/v1

目标是让同一套停车调查流程处理不同控制器的录制。先确认速度命令和反馈分别代表什么，再选择配置。底盘轮数不足以确定信号含义。

## 哪些录制可以接入

D01 读取单台车的 ROS 2 MCAP，要求包含上游指令、输出指令和 Odometry。平滑指令和仲裁输出按[实际控制链](control-chains.md)声明。目标、监测器及扫描提供停车背景。没有平滑器时请勿把同一话题填入两个角色。平台不会向底盘发指令。

| 控制器语义 | 可复用配置 | 需要检查 |
|---|---|---|
| 双轮差速、部分四轮差速 | [differential](../examples/profiles/differential.json) | 指令使用纵向速度和偏航角速度，明显的横移请求会阻断判断 |
| 左右两侧差速的四轮或履带 | [skid_steer](../examples/profiles/skid-steer.json) | 指令与差速共用判据。轮履打滑需要外部观测 |
| 麦克纳姆轮、全向轮 | [omnidirectional](../examples/profiles/omnidirectional.json) | 横移时纵向速度可以为零。检查 Vy |
| 阿克曼 | [ackermann](../examples/profiles/ackermann.json) | 接受 Twist、TwistStamped、AckermannDrive 和 AckermannDriveStamped。转向角与偏航角速度分开处理 |
| 自定义车速和转角 | [vendor](../examples/profiles/vendor.json) | 声明消息类型、字段路径和单位 |

各配置均支持 Twist 和 TwistStamped。示例中的 measured 是对合成反馈的声明。应用到现场前核对里程计数据源。measured 代表来自测量或基于测量的估计，仍可能受打滑、漂移和滤波延迟影响。open_loop 表示由控制指令推算。unknown 为默认值。后两种配置都会要求补采。未提供 motion 的旧清单仍可复核，接入检查会提示确认来源。

接口依据见 [ROS 2 差速控制器](https://control.ros.org/jazzy/doc/ros2_controllers/diff_drive_controller/doc/userdoc.html)、[麦克纳姆轮控制器](https://control.ros.org/jazzy/doc/ros2_controllers/mecanum_drive_controller/doc/userdoc.html)、[转向控制器](https://control.ros.org/jazzy/doc/ros2_controllers/steering_controllers_library/doc/userdoc.html)及 [AckermannDrive 消息定义](https://github.com/ros-drivers/ackermann_msgs/blob/ros2/msg/AckermannDrive.msg)。

## 使用已有配置

从项目根目录运行。apply-profile 将配置固化到新清单的 deployment.motion 中，保留原有部署信息。输出须与原清单同目录且不能覆盖已有文件。新清单不依赖外部配置文件，配置内容参与输入摘要、证据引用和云端授权校验。

~~~sh
uv run --locked nav2-triage apply-profile examples/incidents/protection.json examples/profiles/differential.json -o examples/incidents/vehicle.json
uv run --locked nav2-triage compatibility examples/incidents/vehicle.json --json
uv run --locked nav2-triage report examples/incidents/vehicle.json -o vehicle.html
~~~

[检查结果](../contracts/v1/compatibility.schema.json)包含每段指令的消息类型、映射、运动状态及阻断原因。ready 表示运动接口可以用于此次调查，退出 0。review 表示信息不全或需核实，blocked 表示存在阻断项，二者退出 1。检查仅覆盖运动接口与时钟，目标和监测器证据是否充分由诊断阶段判断。

## 适配自定义 ROS 2 消息

[示例清单](../examples/motion/vendor.json)中，输出通道采用 demo_robot_msgs/msg/ChassisRequest。下面的映射将毫米每秒和角度转换为米每秒和弧度。替换真实消息类型与字段后，使用 apply-profile 加载。

~~~json
{
  "version": "motion/v1",
  "kinematics": "ackermann",
  "odometry_source": "measured",
  "adapters": [{
    "message_type": "demo_robot_msgs/msg/ChassisRequest",
    "speed": "speed_mm_s",
    "steering_angle": "angle_deg",
    "linear_unit": "mm/s",
    "angular_unit": "deg"
  }]
}
~~~

[配置契约](../contracts/v1/motion-profile.schema.json)允许最多八种自定义指令类型。每种类型只注册一次，不能覆盖内置消息。字段路径最多六层，例如 drive.speed。speed 表示有符号纵向速度，另外必须选择 yaw_rate 或 steering_angle 之一。全向指令还需 lateral。支持 m/s、mm/s、km/h。角度使用 rad 或 deg，角速度对应 rad/s 或 deg/s。配置仅提取数值字段，不加载用户脚本。无法解码时保留缺证状态。

## 直接体验的案例

| 清单 | 观察结果 |
|---|---|
| [横向行驶](../examples/motion/mecanum.json) | 默认展示 Vy。Vx 全程为零时仍能看到真实的横移指令变化 |
| [同一录制选错车型](../examples/motion/wrong-profile.json) | 横移请求与差速接口冲突，提示复核配置 |
| [开环反馈](../examples/motion/open-loop.json) | 不能以指令推算的里程计确认停车 |
| [阿克曼转向](../examples/motion/ackermann.json) | 切换到 δ 观察停车后的非零转向角，未提供转角的信号不补零 |
| [厂商字段](../examples/motion/vendor.json) | 400 mm/s 映射为 0.4 m/s，16° 映射为约 0.279 rad |

上述样例由[脚本](../scripts/make_motion_examples.py)生成，仅用于接口演示。尚未支持裸 CAN 帧、串口字节流、轮速到车体运动的反算、舵机标定或自动发现任意导航拓扑。需要先将这些数据转换为有明确语义的录制，再接入本流程。
