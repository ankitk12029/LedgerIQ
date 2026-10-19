{#- Use the custom schema name as-is (STAGING, MARTS, ...) instead of dbt's default <target_schema>_<custom>.
    The ci target puts everything in one throwaway schema (CI_<run_id>) so parallel runs never collide. -#}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if target.name == 'ci' or custom_schema_name is none -%}
        {{ target.schema | trim }}
    {%- else -%}
        {{ custom_schema_name | trim | upper }}
    {%- endif -%}
{%- endmacro %}
