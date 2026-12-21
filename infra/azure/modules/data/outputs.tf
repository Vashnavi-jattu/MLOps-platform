output "postgres_host" { value = azurerm_postgresql_flexible_server.main.fqdn }
output "postgres_server_name" { value = azurerm_postgresql_flexible_server.main.name }
output "storage_account_name" { value = azurerm_storage_account.main.name }
output "artifacts_container_id" { value = azurerm_storage_container.artifacts.id }
output "key_vault_id" { value = azurerm_key_vault.main.id }
output "key_vault_name" { value = azurerm_key_vault.main.name }
