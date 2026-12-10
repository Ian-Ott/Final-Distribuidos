terraform {
  backend "gcs" {
    bucket = "tp-final-sdypp26-tfstate2"
    prefix = "terraform/state"
  }
}
