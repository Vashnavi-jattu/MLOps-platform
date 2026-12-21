output "name" { value = azurerm_linux_web_app.main.name }
output "url" { value = "https://${azurerm_linux_web_app.main.default_hostname}" }
