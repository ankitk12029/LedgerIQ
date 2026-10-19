{#- Drops the per-run CI schema. Refuses to touch anything that is not named CI_*. -#}
{% macro drop_ci_schema() %}
    {% if target.name != 'ci' or not target.schema.upper().startswith('CI_') %}
        {{ exceptions.raise_compiler_error("drop_ci_schema only runs on the ci target and CI_* schemas") }}
    {% endif %}
    {% do run_query("drop schema if exists " ~ target.database ~ "." ~ target.schema ~ " cascade") %}
    {{ log("dropped schema " ~ target.schema, info=True) }}
{% endmacro %}
