variable "resource_group_name" { type = string }
variable "location" { type = string }
variable "tags" { type = map(string) }
variable "name" { type = string }
variable "subnet_id" { type = string }
variable "node_size" { type = string }
variable "node_count" { type = object({ min = number, max = number }) }
variable "operator_ip_ranges" { type = list(string) }
variable "log_analytics_workspace_id" { type = string }
variable "registry_id" { type = string }
variable "artifacts_container_id" { type = string }
variable "key_vault_id" { type = string }
