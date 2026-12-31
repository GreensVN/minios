# G Language Extension for VS Code (`glsp`)

Extension VS Code chính thức cho ngôn ngữ hệ thống **G** (`.g`), cung cấp **syntax highlighting** (TextMate grammar + đóng mở ngoặc/comment tự động) và kết nối trực tiếp tới Language Server [`tools/glsp/`](../../tools/glsp/) qua JSON-RPC stdio.

## Yêu cầu hệ thống
- **VS Code** `>= 1.80.0`
- **Python 3** (`python3` trên Linux/macOS hoặc `python` trên Windows) để chạy `tools/glsp/__main__.py` (hoặc `python3 -m tools.glsp`)
- **Node.js & npm** (chỉ cần khi phát triển hoặc tự đóng gói `.vsix`)

## Tính năng hỗ trợ

### Syntax & Editor
- Highlight cú pháp ngôn ngữ G: từ khóa, kiểu nguyên thủy (`int`, `u8`..`u64`, `i8`..`i64`, `usize`, `f32`/`f64`, `bool`, `str`, `slice`), khai báo `struct`/`enum`/`trait`/`impl`, hằng số, chuỗi, số (hex/bin/float), thuộc tính `@...`, comment `//` và `/* ... */` lồng nhau.
- Tự động đóng cặp ngoặc/nháy, thụt lề khối `{ ... }` và toggle comment (`Ctrl+/`).

### Language Server (`glsp` — LSP 3.17)
| Tính năng | Phương thức LSP | Phím tắt mặc định (VS Code) | Mô tả |
|---|---|---|---|
| Chẩn đoán thời gian thực | `textDocument/publishDiagnostics` | Tự động khi mở/sửa/lưu | Báo lỗi cú pháp, kiểu và memcheck CFG (`E`/`W`) kèm `relatedInformation` (span phụ). |
| Quick-fix | `textDocument/codeAction` | `Ctrl+.` | Áp dụng `FixIt` từ trình biên dịch (vd đổi tên biến chưa dùng thành `_x`). |
| Xem kiểu & chữ ký | `textDocument/hover` | Rê chuột / `Ctrl+K Ctrl+I` | Hiển thị kiểu `GType` suy luận và chữ ký hàm, struct, enum, field, method. |
| Nhảy tới định nghĩa | `textDocument/definition` | `F12` | Nhảy tới khai báo hàm, struct, field, method, enum, hằng, biến cục bộ (kể cả xuyên `import`). |
| Gợi ý mã | `textDocument/completion` | `Ctrl+Space` hoặc gõ `.`, `:` | Gợi ý biến/tham số trong scope, khai báo cấp cao, từ khóa, field/method sau `.` và biến thể enum sau `::`. |
| Cây Outline | `textDocument/documentSymbol` | `Ctrl+Shift+O` | Hiển thị cấu trúc phân cấp hàm, struct/field, impl/method, enum/variant, trait, const/global của tệp hiện tại. |
| Tìm mọi tham chiếu | `textDocument/references` | `Shift+F12` | Liệt kê tất cả vị trí sử dụng biến cục bộ, hàm, struct/field, method, enum/variant (kể cả xuyên `import`). |
| Đổi tên ký hiệu | `textDocument/prepareRename`, `textDocument/rename` | `F2` | Đổi tên an toàn trên một hoặc nhiều tệp (`WorkspaceEdit`), tự chặn từ khóa, `self` và định danh không hợp lệ. |
| Gợi ý tham số khi gọi | `textDocument/signatureHelp` | Tự động khi gõ `(` hoặc `,` (`Ctrl+Shift+Space`) | Hiển thị chữ ký hàm/method/builtin và làm nổi bật tham số hiện tại (hỗ trợ lời gọi lồng nhau, tự bỏ qua receiver `self` trên method). |
| Định dạng mã nguồn | `textDocument/formatting` | `Shift+Alt+F` | Chuẩn hóa thụt lề (`tabSize`/`insertSpaces`), khoảng trắng toán tử 1/2 ngôi, generic `<T>`, bảo toàn chuỗi và comment `//` / `/* ... */` (dùng chung với CLI `tools/gfmt.py`). |
| Tô màu ngữ nghĩa | `textDocument/semanticTokens/full` | Tự động | Tô màu dựa trên `Checker` (phân biệt `struct`, `enum`, `enumMember`, `property`, `method`, `parameter`, biến `mut`/`const`, kiểu nguyên thủy và builtin). |

## Chạy thử (Development Mode)
```bash
cd G/editors/vscode
npm install
npm run lint
```
1. Mở thư mục `G/editors/vscode` trong VS Code.
2. Nhấn **F5** để mở cửa sổ **Extension Development Host**.
3. Mở một tệp `.g` bất kỳ trong kho `G/` — extension sẽ tự tìm `tools/glsp/__main__.py` và khởi động `glsp`.
4. Có thể khởi động lại server bất cứ lúc nào qua Command Palette (`Ctrl+Shift+P`) → **G: Restart Language Server (glsp)**.

## Đóng gói & cài đặt tệp `.vsix`

### 1. Cài phụ thuộc và kiểm tra cú pháp
```bash
cd G/editors/vscode
npm install
npm run lint
```

### 2. Đóng gói `.vsix` bằng `vsce`
Chạy trực tiếp qua `npx` (không cần cài global):
```bash
npx @vscode/vsce package --allow-missing-repository
```
Lệnh trên sẽ tạo tệp `g-lang-0.30.0.vsix` ngay trong thư mục `G/editors/vscode/` (tên tệp theo trường `name` và `version` trong `package.json`).

### 3. Cài đặt `.vsix` vào VS Code
- **Cách 1 (dòng lệnh):**
  ```bash
  code --install-extension g-lang-0.30.0.vsix
  ```
- **Cách 2 (giao diện VS Code):** Mở tab **Extensions** (`Ctrl+Shift+X`) → bấm biểu tượng **`...`** góc trên bên phải → chọn **Install from VSIX...** → trỏ tới `g-lang-0.30.0.vsix`.

### 4. Nâng cấp hoặc gỡ cài đặt
- Khi cập nhật phiên bản mới, đóng gói lại `.vsix` và chạy lại `code --install-extension g-lang-<version>.vsix --force` rồi reload cửa sổ VS Code.
- Để gỡ: `code --uninstall-extension greensvn.g-lang`.

## Cấu hình (`settings.json`)

| Khóa | Mặc định | Mô tả |
|---|---|---|
| `glsp.pythonPath` | `"python3"` | Trình thông dịch Python để chạy `tools/glsp/__main__.py` (hoặc `python3 -m tools.glsp`) (trên Windows thường đặt `"python"` hoặc `"py"`). |
| `glsp.serverPath` | `""` | Đường dẫn tùy chọn tới `tools/glsp.py` (hỗ trợ `${workspaceFolder}`). Để trống để tự tìm trong workspace hoặc thư mục `G/`. |
| `glsp.freestanding` | `false` | Bật cờ `--freestanding` khi phát triển kernel/OS. |
| `glsp.target` | `""` | Target triple truyền vào `--target` (vd `x86_64-linux`, `x86_64-elf`, `i686-elf`, `wasm32`). |
| `glsp.noWarnings` | `false` | Tắt toàn bộ cảnh báo (`--no-warnings`). |
| `glsp.warningsAsErrors` | `false` | Coi mọi cảnh báo là lỗi (`-W`). |

Ví dụ cấu hình bật tự động format khi lưu cho tệp `.g` và chế độ freestanding cho kernel:
```json
{
  "[g]": {
    "editor.defaultFormatter": "greensvn.g-lang",
    "editor.formatOnSave": true,
    "editor.tabSize": 4,
    "editor.insertSpaces": true
  },
  "glsp.freestanding": true,
  "glsp.target": "x86_64-elf"
}
```

## Xử lý sự cố nhanh
- **Không khởi động được `glsp` trên Windows**: Đặt `"glsp.pythonPath": "python"` (hoặc đường dẫn đầy đủ tới `python.exe`) trong `settings.json`, sau đó chạy **G: Restart Language Server (glsp)**.
- **Mở thư mục ngoài kho `G/`**: Chỉ định rõ `"glsp.serverPath": "/duong/dan/toi/G/tools/glsp.py"`.
- **Xem log máy chủ**: Mở bảng **Output** (`Ctrl+Shift+U`) và chọn kênh **G Language Server (glsp)**.
