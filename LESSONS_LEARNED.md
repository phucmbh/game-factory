# LESSONS_LEARNED

<!-- Mỗi bài: "## [NHÓM] ID | tiêu đề", dòng keys (từ khóa/thông báo lỗi), rồi quy tắc.
     Nhóm hợp lệ: CORE, GDScript, UI, Scene. CORE luôn được nạp. -->

## [CORE] C001 | Chỉ dùng API Godot 4
keys: yield, instance(, export var, KinematicBody
Dùng await, instantiate(), @export, CharacterBody2D/3D. Không dùng cú pháp Godot 3.

## [CORE] C002 | Chỉ tham chiếu file có thật
keys: res://, Failed to load, preload
Mọi đường dẫn res:// phải có trong repo hoặc được khai báo trong ASSETS.md.

## [GDScript] G001 | Lấy node con bằng @onready
keys: null instance, on a null value, $
Viết `@onready var label: Label = $Label`. Không gọi $Node khi khai báo biến thường.

## [GDScript] G002 | Khai báo kiểu rõ khi giá trị là Variant
keys: Cannot infer the type, :=
Giá trị lấy từ Dictionary hoặc Array không định kiểu thì viết `var hp: int = data["hp"]`, không dùng `:=`.

## [GDScript] G003 | Kết nối signal bằng Callable
keys: connect, signal, pressed, button, nút
Viết `button.pressed.connect(_on_pressed)`, không truyền tên hàm dạng chuỗi.

## [GDScript] G004 | move_and_slide không nhận tham số
keys: move_and_slide, velocity, Too many arguments
Gán `velocity` trước, rồi gọi `move_and_slide()`.

## [UI] U001 | Container tự quyết định vị trí con
keys: container, position, size, layout
Con của VBox/HBox/Grid: dùng size_flags và custom_minimum_size, không đặt position/size.

## [UI] U002 | Lớp phủ không được chặn input
keys: mouse_filter, click, button, nút, overlay, touch
Control phủ màn hình chỉ để trang trí phải đặt `mouse_filter = MOUSE_FILTER_IGNORE`.

## [UI] U003 | HUD đặt trong CanvasLayer
keys: hud, camera, CanvasLayer
HUD là con của CanvasLayer để không trôi theo camera.

## [Scene] S001 | parent trong file .tscn
keys: parent, [node, Parse Error: res://scenes, invalid parent
Node gốc không có parent. Con trực tiếp dùng parent=".". Cháu dùng parent="TênCha".

## [Scene] S002 | ID tài nguyên phải khớp
keys: ext_resource, ExtResource, sub_resource, uid
Mỗi ExtResource("id") phải có [ext_resource] cùng id. Không tự bịa uid.

## [Scene] S003 | Hoãn thay đổi vật lý trong callback
keys: flushing queries, body_entered, area_entered, monitoring
Trong callback va chạm, dùng set_deferred() hoặc call_deferred() khi đổi shape, monitoring hay thêm body.

## [Scene] S004 | Body và Area cần có shape
keys: CollisionShape, collision, Area2D, Area3D
CharacterBody, StaticBody, Area phải có node CollisionShape với thuộc tính shape đã gán.
