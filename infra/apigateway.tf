# HTTP API for upload links. Fronted by CloudFront at /api/* (cloudfront.tf).

module "upload_api" {
  source  = "terraform-aws-modules/apigateway-v2/aws"
  version = "~> 6.1"

  name          = "${local.name}-upload-api"
  description   = "Upload links for the document processing demo. Called through CloudFront at /api/."
  protocol_type = "HTTP"

  create_domain_name = false

  # Public endpoint, throttle it.
  stage_default_route_settings = {
    throttling_burst_limit = 10
    throttling_rate_limit  = 5
  }

  routes = {
    "POST /api/uploads" = {
      integration = {
        uri                    = module.create_upload_url.lambda_function_arn
        payload_format_version = "2.0"
      }
    }
  }
}
