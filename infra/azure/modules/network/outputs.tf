output "aks_subnet_id" { value = azurerm_subnet.aks.id }
output "database_subnet_id" { value = azurerm_subnet.database.id }
output "endpoints_subnet_id" { value = azurerm_subnet.endpoints.id }
output "postgres_dns_zone_id" { value = azurerm_private_dns_zone.main["postgres"].id }
output "blob_dns_zone_id" { value = azurerm_private_dns_zone.main["blob"].id }
output "vault_dns_zone_id" { value = azurerm_private_dns_zone.main["vault"].id }
