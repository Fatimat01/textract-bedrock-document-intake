# Static site from S3 via OAC. /api/* proxied to API Gateway, so same origin
# and no CORS on the API.

module "website_cdn" {
  source  = "terraform-aws-modules/cloudfront/aws"
  version = "~> 6.8"

  comment             = "${local.name} upload page"
  default_root_object = "index.html"
  price_class         = "PriceClass_100"
  wait_for_deployment = false

  origin_access_control = {
    website = {
      description      = "CloudFront access to the upload page bucket"
      origin_type      = "s3"
      signing_behavior = "always"
      signing_protocol = "sigv4"
    }
  }

  origin = {
    website = {
      domain_name               = module.website_bucket.s3_bucket_bucket_regional_domain_name
      origin_access_control_key = "website"
    }
    api = {
      domain_name = trimprefix(module.upload_api.api_endpoint, "https://")
      custom_origin_config = {
        http_port              = 80
        https_port             = 443
        origin_protocol_policy = "https-only"
      }
    }
  }

  default_cache_behavior = {
    target_origin_id       = "website"
    viewer_protocol_policy = "redirect-to-https"
    allowed_methods        = ["GET", "HEAD"]
    cache_policy_name      = "Managed-CachingOptimized"
    # HSTS, X-Content-Type-Options, X-Frame-Options, Referrer-Policy, XSS.
    response_headers_policy_name = "Managed-SecurityHeadersPolicy"
  }

  ordered_cache_behavior = [
    {
      path_pattern           = "/api/*"
      target_origin_id       = "api"
      viewer_protocol_policy = "https-only"
      allowed_methods        = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
      cache_policy_name      = "Managed-CachingDisabled"
      # API Gateway rejects CloudFront's Host header. Forward everything else.
      origin_request_policy_name = "Managed-AllViewerExceptHostHeader"
    }
  ]

  viewer_certificate = {
    cloudfront_default_certificate = true
  }
}
