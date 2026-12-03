#[tauri::command]
pub fn get_hostname() -> String {
    rqs_lib::system_hostname().unwrap_or(String::from("Unknown"))
}
