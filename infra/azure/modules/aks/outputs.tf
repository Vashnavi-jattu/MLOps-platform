output "cluster_name" { value = azurerm_kubernetes_cluster.main.name }
output "workload_client_id" { value = azurerm_user_assigned_identity.workload.client_id }
output "oidc_issuer_url" { value = azurerm_kubernetes_cluster.main.oidc_issuer_url }
