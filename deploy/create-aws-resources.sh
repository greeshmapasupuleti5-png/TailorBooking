#!/usr/bin/env bash
# Provision TailorBooking Amazon DynamoDB tables and Amazon SNS topic.
# Run with an authorized AWS CLI profile (never hardcode access keys).
set -euo pipefail

REGION="${AWS_REGION:-ap-south-1}"
SNS_TOPIC_NAME="${SNS_TOPIC_NAME:-TailorBookingNotifications}"

echo "Provisioning TailorBooking AWS resources in region: ${REGION}"

create_table_pk() {
  local name="$1" pk="$2"
  aws dynamodb create-table \
    --region "$REGION" \
    --table-name "$name" \
    --attribute-definitions "AttributeName=${pk},AttributeType=S" \
    --key-schema "AttributeName=${pk},KeyType=HASH" \
    --billing-mode PAY_PER_REQUEST \
    --tags Key=Project,Value=TailorBooking >/dev/null && echo "Created table: $name" || echo "Table may already exist: $name"
}

create_table_pk_sk() {
  local name="$1" pk="$2" sk="$3"
  aws dynamodb create-table \
    --region "$REGION" \
    --table-name "$name" \
    --attribute-definitions "AttributeName=${pk},AttributeType=S" "AttributeName=${sk},AttributeType=S" \
    --key-schema "AttributeName=${pk},KeyType=HASH" "AttributeName=${sk},KeyType=RANGE" \
    --billing-mode PAY_PER_REQUEST \
    --tags Key=Project,Value=TailorBooking >/dev/null && echo "Created table: $name" || echo "Table may already exist: $name"
}

create_table_pk    "TailorUsers"         "user_id"
create_table_pk    "TailorServices"      "service_id"
create_table_pk_sk "TailorAppointments"  "appointment_id" "scheduled_date"
create_table_pk_sk "TailorMeasurements"  "customer_id"    "profile_id"
create_table_pk_sk "TailorOrders"        "order_id"       "created_at"
create_table_pk_sk "TailorDeliveries"    "delivery_id"    "delivery_date"
create_table_pk_sk "TailorNotifications" "notification_id" "created_at"

TOPIC_ARN=$(aws sns create-topic \
  --region "$REGION" \
  --name "$SNS_TOPIC_NAME" \
  --tags Key=Project,Value=TailorBooking \
  --query "TopicArn" --output text)

echo "SNS Topic ARN: ${TOPIC_ARN}"
echo "Next steps:"
echo "  1. Subscribe an email or SMS endpoint to ${TOPIC_ARN}"
echo "  2. Update deploy/iam-policy.json with your AWS Account ID and region"
echo "  3. Attach the IAM role instance profile to your EC2 instance"
echo "  4. Export APP_MODE=aws, AWS_REGION=${REGION}, and SNS_TOPIC_ARN=${TOPIC_ARN}"
