# G Language Extension for VS Code (`glsp`)

Extension VS Code tối giản cung cấp **syntax highlighting** (`.g`) và kết nối trực tiếp tới Language Server [`tools/glsp.py`](../../tools/glsp.py) qua stdio.

## Tính năng
- Highlight cú pháp ngôn ngữ G (từ khóa, kiểu nguyên thủy, struct/enum/trait/impl, chuỗi, số, thuộc tính `@...`, comment `//` và `/* ... */`).
- Chẩn đoán lỗi/cảnh báo thời gian thực (`publishDiagnostics`, gồm mã lỗi `E`/`W` và span phụ memcheck).
- Quick-fix tự động (`codeAction`), xem kiểu `GType` khi rê chuột (`hover`), nhảy định nghĩa nội tệp & xuyên `import` (`definition`), gợi ý mã (`completion` sau `.`, `::` và định danh), và cây Outline (`documentSymbol`).

## Cài đặt & chạy thử
```bash
cd G/editors/vscode
npm install
```
1. Mở thư mục `G/editors/vscode` trong VS Code và nhấn **F5** để chạy **Extension Development Host**.
2. Mở một tệp `.g` bất kỳ trong kho `G/` — extension sẽ tự tìm `tools/glsp.py` và khởi động `glsp`.

Đóng gói thành `.vsix` để cài cố định:
```bash
npx @vscode/vsce package
code --install-extension g-lang-0.30.0.vsix
```

## Cấu hình (`settings.json`)
| Khóa | Mặc định | Mô tả |
|---|---|---|
| `glsp.pythonPath` | `"python3"` | Trình thông dịch Python để chạy `glsp.py` |
| `glsp.serverPath` | `""` | Đường dẫn tùy chọn tới `tools/glsp.py` (hỗ trợ `${workspaceFolder}`) |
| `glsp.freestanding` | `false` | Bật cờ `--freestanding` (kernel/OS) |
| `glsp.target` | `""` | Target triple truyền vào `--target` (vd `x86_64-elf`, `wasm32`) |
| `glsp.noWarnings` | `false` | Truyền `--no-warnings` |
| `glsp.warningsAsErrors` | `false` | Truyền `-W` |
