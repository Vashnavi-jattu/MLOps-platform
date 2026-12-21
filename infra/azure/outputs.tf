output "resource_group" { value = azurerm_resource_group.main.name }
output "cluster_name" { value = module.aks.cluster_name }
output "registry_login_server" { value = module.registry.login_server }
output "key_vault_name" { value = module.data.key_vault_name }
output "tenant_id" { value = data.azurerm_client_config.current.tenant_id }
output "postgres_host" { value = module.data.postgres_host }
output "postgres_server_name" { value = module.data.postgres_server_name }
output "storage_account_name" { value = module.data.storage_account_name }
output "workload_client_id" {
  description = "Client ID of the identity used by MLflow and the control API pods."
  value       = module.aks.workload_client_id
}
output "ingress_ip" { value = module.aks.ingress_ip }
output "dashboard_name" { value = module.web.name }
output "dashboard_url" { value = module.web.url }
output "github_client_id" {
  description = "AZURE_CLIENT_ID for GitHub Actions."
  value       = module.cicd.client_id
}
