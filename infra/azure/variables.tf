variable "subscription_id" {
  description = "Azure subscription to deploy into."
  type        = string
}

variable "location" {
  description = "Azure region (prices in docs/azure-architecture.md are for canadacentral)."
  type        = string
  default     = "canadacentral"
}

variable "name" {
  description = "Short prefix for resource names: lowercase letters and digits."
  type        = string
  default     = "mlops"
  validation {
    condition     = can(regex("^[a-z][a-z0-9]{2,9}$", var.name))
    error_message = "name must be 3-10 lowercase letters or digits, starting with a letter."
  }
}

variable "operator_ip_ranges" {
  description = "CIDR ranges allowed to reach the AKS API server and Key Vault, e.g. [\"203.0.113.7/32\"]."
  type        = list(string)
  validation {
    condition     = length(var.operator_ip_ranges) > 0 && !contains(var.operator_ip_ranges, "0.0.0.0/0")
    error_message = "List at least one operator range; 0.0.0.0/0 is not allowed."
  }
}

variable "node_size" {
  description = "AKS node VM size."
  type        = string
  default     = "Standard_D2s_v5"
}

variable "node_count" {
  description = "Minimum and maximum AKS nodes."
  type        = object({ min = number, max = number })
  default     = { min = 2, max = 4 }
}

variable "postgres_password_version" {
  description = "Increase by 1 to rotate the generated PostgreSQL password."
  type        = number
  default     = 1
}

variable "github_repository" {
  description = "owner/name allowed to deploy through GitHub OIDC."
  type        = string
  default     = "Vashnavi-jattu/MLOps-platform"
}

variable "api_url" {
  description = "Public HTTPS URL of the control API, ending in /api/v1."
  type        = string
}

variable "monthly_budget_usd" {
  description = "Budget for the resource group; alerts at 50, 80, and 100 percent."
  type        = number
  default     = 40
}

variable "budget_alert_emails" {
  description = "Addresses that receive budget alerts."
  type        = list(string)
}

variable "budget_start_date" {
  description = "First day of the month the budget starts, e.g. 2027-01-01T00:00:00Z."
  type        = string
}
