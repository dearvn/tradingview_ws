/**
 * Tiny i18n: source strings are English and double as keys; other languages map English -> translation.
 * Missing keys fall back to English. `{name}` placeholders are filled from `vars`.
 * Add a language: add it to LANGS and a dictionary to DICTS.
 */
import { load, save } from "./storage";

export const LANGS = [["en", "English"], ["vi", "Tiếng Việt"]] as const;
export type Lang = (typeof LANGS)[number][0];

const vi: Record<string, string> = {
  // my TradingView (layouts + private indicators)
  "My TradingView": "TradingView của tôi",
  "Chart layouts": "Layout chart",
  "Search your layouts": "Tìm layout của bạn",
  "Search your indicators": "Tìm chỉ báo của bạn",
  "Opens the layout's symbol, interval and your indicators with their saved settings.": "Mở đúng mã, khung thời gian và các chỉ báo của bạn với thông số đã lưu.",
  "Adds the indicator to {sym}. It runs on TradingView with your account, the code stays private.": "Thêm chỉ báo vào {sym}. Chỉ báo chạy trên TradingView bằng tài khoản của bạn, mã nguồn vẫn được giữ kín.",
  "This layout has no chart to open": "Layout này không có chart nào để mở",
  "Nothing found": "Không tìm thấy",
  "strategy": "strategy",
  "published": "công khai",
  "invite-only": "invite-only",
  "private": "riêng tư",
  "Added {name} to {sym}": "Đã thêm {name} vào {sym}",
  "Opened {name}": "Đã mở {name}",
  "{n} more charts not shown (max 4)": "còn {n} chart không hiển thị (tối đa 4)",
  "Indicator": "Chỉ báo",
  "Not drawn yet: {x}": "Chưa vẽ được: {x}",
  "＋ My TradingView indicators…": "＋ Chỉ báo TradingView của tôi…",
  "Private, invite-only and built-in indicators from your account": "Chỉ báo riêng, invite-only và có sẵn trong tài khoản của bạn",
  "Open a chart layout saved on TradingView": "Mở layout chart đã lưu trên TradingView",
  // login
  "This page needs the access token of the running app. Open it with ./scripts/run.sh open (logs you in automatically), or paste the token from launch.json.":
    "Trang này cần mã truy cập của app đang chạy. Mở bằng ./scripts/run.sh open (tự đăng nhập), hoặc dán token trong launch.json.",
  "Access token": "Mã truy cập",
  "Checking…": "Đang kiểm tra…",
  "Enter": "Vào",
  // chart types / timezones / search
  "Candles": "Nến",
  "Exchange": "Giờ sàn",
  "Vietnam": "Việt Nam",
  "Local": "Máy tính",
  "All": "Tất cả",
  'Search: ES, NQ, AAPL, BTCUSDT or an id like "CME_MINI:ES1!"': 'Tìm mã: ES, NQ, AAPL, BTCUSDT hoặc nhập id "CME_MINI:ES1!"',
  "Popular · {type} — type to search more": "Phổ biến · {type} — gõ để tìm thêm",
  "Recent · Popular": "Gần đây · Phổ biến",
  "Popular": "Phổ biến",
  "No results for “{q}”": "Không tìm thấy “{q}”",
  // workspace / toolbar
  "🔔 EMA20 × EMA50 alert on {sym} {iv} (on bar close)": "🔔 Cảnh báo EMA20 × EMA50 trên {sym} {iv} (khi nến đóng)",
  "Cursor (Esc)": "Con trỏ (Esc)",
  "Horizontal line (Alt+H)": "Đường ngang (Alt+H)",
  "Price range (Alt+B)": "Vùng giá (Alt+B)",
  "Measure (Alt+M / Shift+click)": "Đo (Alt+M / Shift+click)",
  "Alert at current price (Alt+A)": "Đặt cảnh báo tại giá hiện tại (Alt+A)",
  "Set alert": "Đặt cảnh báo",
  "🔔 Alert set: {sym} crosses {price}": "🔔 Đã đặt cảnh báo {sym} cắt {price}",
  "Customize": "Tùy chỉnh",
  "Undo (⌘Z)": "Hoàn tác (⌘Z)",
  "Undo": "Hoàn tác",
  "Redo (⇧⌘Z)": "Làm lại (⇧⌘Z)",
  "Redo": "Làm lại",
  "Remove all drawings": "Xóa tất cả hình vẽ",
  "Reset view": "Đặt lại khung nhìn",
  "Lost connection to the chart server, retrying…": "Mất kết nối tới server chart, đang thử lại…",
  "Log in again": "Đăng nhập lại",
  "Disconnected": "Mất kết nối",
  "{n} streams reconnecting": "{n} luồng đang kết nối lại",
  "Interval:": "Khung thời gian:",
  " min · Enter": " phút · Enter",
  "Alert set": "Đã đặt cảnh báo",
  // top bar
  "Previous symbol": "Quay lại mã trước",
  "Change symbol (just start typing)": "Đổi mã (gõ chữ bất kỳ)",
  "Interval": "Khung thời gian",
  "Chart type": "Kiểu chart",
  "Indicators": "Chỉ báo",
  "Runs on the server, checked on bar close": "Chạy trên server, xét khi nến đóng",
  "🔔 EMA20 × EMA50 alert": "🔔 Cảnh báo EMA20 × EMA50",
  "Multi-expiry expected move": "Expected move nhiều kỳ hạn",
  "Strikes around ATM": "Strike quanh ATM",
  "Chart layout": "Bố cục nhiều chart",
  "1 chart": "1 chart",
  "2 charts side by side": "2 chart ngang",
  "2 charts stacked": "2 chart dọc",
  "3 charts": "3 chart",
  "4 charts (2×2)": "4 chart (2×2)",
  "Sync crosshair": "Đồng bộ crosshair",
  "Timezone": "Múi giờ",
  "Alerts (Alt+A to add quickly)": "Cảnh báo (Alt+A để đặt nhanh)",
  "Language": "Ngôn ngữ",
  // alerts
  "Could not create alert: {e}": "Không tạo được cảnh báo: {e}",
  "Error: {e}": "Lỗi: {e}",
  "Crosses": "Cắt qua",
  "Rises above ≥": "Vượt lên ≥",
  "Falls below ≤": "Xuống dưới ≤",
  "Alerts": "Cảnh báo",
  "{n} active · runs on the server": "{n} đang chạy · chạy trên server",
  "Close": "Đóng",
  "No alerts yet. Press": "Chưa có cảnh báo. Nhấn",
  "on the chart, or right-click →": "trên chart, hoặc chuột phải →",
  "Open chart": "Mở chart",
  "EMA cross (either way)": "EMA cắt (2 chiều)",
  "EMA cross up": "EMA cắt lên",
  "EMA cross down": "EMA cắt xuống",
  "Exits range": "Ra khỏi vùng",
  "Crosses trend line": "Cắt trend line",
  "segment": "đoạn",
  "Note": "Ghi chú",
  "Repeat (at most once per minute)": "Lặp lại (tối đa 1 lần/phút)",
  "Active — click to disable": "Đang chạy — click để tắt",
  "Triggered {time}": "Đã kích hoạt {time}",
  "Disabled": "Đang tắt",
  "Delete": "Xóa",
  "Send to: browser": "Gửi tới: trình duyệt",
  "Test message sent": "Đã gửi tin thử",
  "Send test": "Gửi thử",
  "Open": "Mở",
  // context menu / selection bar
  "Edit alert…": "Sửa cảnh báo…",
  "Delete alert": "Xóa cảnh báo",
  "🔔 Alert at {price}": "🔔 Đặt cảnh báo tại {price}",
  "Horizontal line at {price}": "Đường ngang tại {price}",
  "Alert when price crosses the trend line": "Cảnh báo khi giá cắt trend line",
  "Alert when price leaves the range": "Cảnh báo khi giá ra khỏi vùng",
  "Alert when price crosses this line": "Cảnh báo khi giá cắt đường này",
  "Delete drawing": "Xóa hình vẽ",
  "Color {c}": "Màu {c}",
  "Width {w}": "Độ dày {w}",
  "Dashed": "Nét đứt",
  "Extend (ray)": "Kéo dài (ray)",
  "Clone": "Nhân bản",
  "Delete (Del)": "Xóa (Del)",
  // options
  "No options for this symbol": "Không có options cho mã này",
  "Close (Alt+O)": "Đóng (Alt+O)",
  "Strike range around price": "Khoảng strike quanh giá",
  "Alert when price leaves this EM band": "Cảnh báo khi giá ra khỏi dải EM này",
  "Exits EM {label}": "Ra khỏi EM {label}",
  "Click a price to open that contract's chart. Δ/IV from the TradingView scanner.": "Click vào giá để mở chart hợp đồng. Δ/IV từ TradingView scanner.",
  "IV history: the server is collecting (every 5 min) — {n} samples.": "Lịch sử IV: server đang thu thập (mỗi 5 phút) — {n} mẫu.",
  "(current IV − min) / (max − min)": "(IV hiện tại − min) / (max − min)",
  "% of samples with IV ≤ current": "% số mẫu có IV ≤ hiện tại",
  "{d} days · {n} samples": "{d} ngày · {n} mẫu",
  "ATM IV history": "Lịch sử ATM IV",
  // legend / pane
  "Last trade": "Giá khớp cuối",
  "vs previous close {p}": "So với đóng cửa phiên trước {p}",
  "Settlement / session close": "Giá settlement / đóng phiên",
  "Delayed {m}m": "Trễ {m}p",
  "Closed": "Đóng cửa",
  "Could not save drawings: {e}": "Không lưu được hình vẽ: {e}",
  "🔔 Alert when price crosses the trend line{ray}": "🔔 Cảnh báo khi giá cắt trend line{ray}",
  "🔔 Alert when price leaves {lo} – {hi}": "🔔 Cảnh báo khi giá ra khỏi vùng {lo} – {hi}",
  "Loading {sym}…": "Đang tải {sym}…",
  "TradingView session error — update TV_SESSIONID in .env": "Session TradingView lỗi — cập nhật TV_SESSIONID trong .env",
  "Logged in to TradingView again": "Đã đăng nhập lại TradingView",
  "Retry": "Thử lại",
  "TradingView connection lost, reconnecting…": "Mất kết nối TradingView, đang kết nối lại…",
  "Strong buy": "Mua mạnh",
  "Buy": "Mua",
  "Strong sell": "Bán mạnh",
  "Sell": "Bán",
  "Neutral": "Trung lập",
  // settings
  "Settings": "Cài đặt",
  "Settings — TradingView session needs attention": "Cài đặt — phiên TradingView cần kiểm tra",
  "Loading…": "Đang tải…",
  "Secrets are stored in {where}, never in plain .env files, and are never sent back to the browser.":
    "Thông tin bí mật được lưu trong {where}, không lưu file .env chữ thường và không bao giờ gửi ngược về trình duyệt.",
  "macOS Keychain": "Keychain của macOS",
  "Windows Credential Manager": "Credential Manager của Windows",
  "system keyring": "keyring của hệ thống",
  "No OS keyring found: secrets are in secrets.json (readable by your user only) in the data folder.":
    "Không tìm thấy keyring hệ thống: thông tin bí mật nằm trong secrets.json (chỉ user của bạn đọc được) trong thư mục dữ liệu.",
  "Data folder:": "Thư mục dữ liệu:",
  "Logged in to TradingView as {u}": "Đã đăng nhập TradingView: {u}",
  "Remove the TradingView session from this computer?": "Xóa phiên TradingView khỏi máy này?",
  "Replace": "Thay",
  "Click again to remove": "Bấm lần nữa để xóa",
  "Remove": "Xóa",
  "Free plan: futures and some exchanges are delayed or unavailable in realtime.": "Gói Free: futures và một số sàn bị trễ hoặc không có realtime.",
  "Paste the sessionid cookie": "Dán cookie sessionid",
  "Hide": "Ẩn",
  "Show": "Hiện",
  "(optional, some accounts need it)": "(không bắt buộc, một số tài khoản cần)",
  "Check & save": "Kiểm tra & lưu",
  "Cancel": "Hủy",
  "Where do I find it?": "Lấy ở đâu?",
  "Open tradingview.com in Chrome/Edge/Firefox and log in.": "Mở tradingview.com trên Chrome/Edge/Firefox và đăng nhập.",
  "Open DevTools (F12 or ⌥⌘I) → Application (Storage in Firefox) → Cookies → https://www.tradingview.com.":
    "Mở DevTools (F12 hoặc ⌥⌘I) → Application (Storage trên Firefox) → Cookies → https://www.tradingview.com.",
  "Copy the value of sessionid (and sessionid_sign) and paste it here.": "Copy giá trị sessionid (và sessionid_sign) rồi dán vào đây.",
  "The sessionid is a full login to your TradingView account. Never share it; logging out on tradingview.com invalidates it.":
    "sessionid là quyền đăng nhập đầy đủ vào tài khoản TradingView. Không chia sẻ cho ai; đăng xuất trên tradingview.com sẽ làm nó hết hiệu lực.",
  "Research tool, not affiliated with TradingView. It runs only on this computer with your own account; you are responsible for following TradingView's Terms of Use. Use at your own risk.":
    "Công cụ nghiên cứu, không liên quan đến TradingView. Chỉ chạy trên máy này với tài khoản của chính bạn; bạn tự chịu trách nhiệm tuân thủ điều khoản của TradingView. Tự chịu rủi ro khi sử dụng.",
  "Alert notifications": "Thông báo cảnh báo",
  "Server-side alerts are always shown in the browser. Add Telegram or Discord to get them on your phone too.":
    "Cảnh báo chạy trên server luôn hiện trong trình duyệt. Thêm Telegram hoặc Discord để nhận cả trên điện thoại.",
  "Saved — type to replace": "Đã lưu — gõ để thay",
  "saved": "đã lưu",
  "Saving…": "Đang lưu…",
  "Save": "Lưu",
  "Notification settings saved": "Đã lưu cài đặt thông báo",
  "+ Telegram / Discord": "+ Telegram / Discord",
  // Pro membership
  "Pro features (GEX levels, setup scanner, IV term structure, alert templates), the private Discord channel and invite-only indicators.":
    "Tính năng Pro (mức GEX, quét setup, cấu trúc IV, mẫu cảnh báo), kênh Discord riêng và indicator invite-only.",
  "Sign in with your Pro account": "Đăng nhập tài khoản Pro",
  "Opening…": "Đang mở…",
  "Approve this code in your browser:": "Xác nhận mã này trong trình duyệt:",
  "Open the page again": "Mở lại trang",
  "Waiting for approval…": "Đang chờ xác nhận…",
  "Pro active": "Pro đang hoạt động",
  "Not subscribed": "Chưa đăng ký",
  "renews {d}": "gia hạn {d}",
  "Subscribe / manage billing": "Đăng ký / quản lý thanh toán",
  "Account": "Tài khoản",
  "Refresh": "Làm mới",
  "Sign out": "Đăng xuất",
  "Click again to sign out": "Bấm lần nữa để đăng xuất",
  "Pro module {v} loaded": "Đã nạp module Pro {v}",
  "Pro module not installed yet — it will be offered as a download.": "Chưa cài module Pro — sẽ có bản tải về.",
  "Pro sign-in is not available in this build yet.": "Bản này chưa hỗ trợ đăng nhập Pro.",
  "Signed in to Pro as {u}": "Đã đăng nhập Pro: {u}",
};

const DICTS: Record<Lang, Record<string, string>> = { en: {}, vi };

let lang: Lang = load<Lang>("lang", "en");
if (!(lang in DICTS)) lang = "en";
document.documentElement.lang = lang;

export const getLang = () => lang;

/** Fires "change" after setLang; App listens and remounts the workspace. */
export const langEvents = new EventTarget();

/** Changes the language and notifies listeners. */
export function setLang(l: Lang) {
  lang = l;
  save("lang", l);
  document.documentElement.lang = l;
  langEvents.dispatchEvent(new Event("change"));
}

export function t(s: string, vars?: Record<string, string | number>) {
  let out = DICTS[lang][s] ?? s;
  if (vars) for (const k in vars) out = out.split(`{${k}}`).join(String(vars[k]));
  return out;
}
