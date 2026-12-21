# Plans the whole configuration with a mocked Azure provider, so it needs no
# account and creates nothing. Run with `make azure-test`.
mock_provider "azurerm" {
  mock_data "azurerm_client_config" {
    defaults = {
      tenant_id = "11111111-1111-1111-1111-111111111111"
      object_id = "22222222-2222-2222-2222-222222222222"
    }
  }
}

variables {
  subscription_id     = "00000000-0000-0000-0000-000000000000"
  operator_ip_ranges  = ["203.0.113.7/32"]
  api_url             = "https://api.example.com/api/v1"
  budget_alert_emails = ["ops@example.com"]
  budget_start_date   = "2027-01-01T00:00:00Z"
}

run "plan" {
  command = plan

  # Terraform cannot mock the nested kubelet identity that AKS returns, so
  # this module is checked by `terraform validate` and the real plan only.
  override_module {
    target = module.aks
    outputs = {
      cluster_name       = "aks-mlops"
      workload_client_id = "33333333-3333-3333-3333-333333333333"
      oidc_issuer_url    = "https://issuer.example.com/"
    }
  }
  assert {
    condition     = azurerm_resource_group.main.name == "rg-mlops"
    error_message = "Everything must live in one resource group."
  }
  assert {
    condition     = length(azurerm_consumption_budget_resource_group.main.notification) == 3
    error_message = "The budget needs alerts at 50, 80, and 100 percent."
  }
}

run "data_is_private" {
  command = plan
  module { source = "./modules/data" }
  variables {
    name                      = "mlops"
    unique_name               = "mlopsabc123"
    resource_group_name       = "rg-mlops"
    location                  = "canadacentral"
    tags                      = {}
    tenant_id                 = "11111111-1111-1111-1111-111111111111"
    operator_object_id        = "22222222-2222-2222-2222-222222222222"
    postgres_password_version = 1
    database_subnet_id        = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-mlops/providers/Microsoft.Network/virtualNetworks/v/subnets/db"
    endpoints_subnet_id       = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-mlops/providers/Microsoft.Network/virtualNetworks/v/subnets/pe"
    postgres_dns_zone_id      = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-mlops/providers/Microsoft.Network/privateDnsZones/mlops.private.postgres.database.azure.com"
    blob_dns_zone_id          = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-mlops/providers/Microsoft.Network/privateDnsZones/privatelink.blob.core.windows.net"
    vault_dns_zone_id         = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-mlops/providers/Microsoft.Network/privateDnsZones/privatelink.vaultcore.azure.net"
  }
  assert {
    condition     = azurerm_postgresql_flexible_server.main.public_network_access_enabled == false
    error_message = "PostgreSQL must not be public."
  }
  assert {
    condition     = azurerm_postgresql_flexible_server.main.backup_retention_days == 7
    error_message = "PostgreSQL must keep 7 days of backups."
  }
  assert {
    condition     = azurerm_storage_account.main.public_network_access == "Disabled" && azurerm_storage_account.main.shared_access_key_enabled == false
    error_message = "Blob Storage must be private and refuse shared keys."
  }
  assert {
    condition     = azurerm_key_vault.main.network_acls[0].default_action == "Deny"
    error_message = "Key Vault must deny unknown networks."
  }
}

run "rejects_open_api_server" {
  command = plan
  override_module {
    target  = module.aks
    outputs = {}
  }
  variables {
    operator_ip_ranges = ["0.0.0.0/0"]
  }
  expect_failures = [var.operator_ip_ranges]
}
