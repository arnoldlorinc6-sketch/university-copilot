"""Database-level append-only guards for manual AI reconciliation decisions."""


def install_resolution_guards(connection):
    if connection.dialect.name == 'sqlite':
        for action in ('UPDATE', 'DELETE'):
            connection.exec_driver_sql(
                f'CREATE TRIGGER uc_ai_resolution_no_{action.lower()} BEFORE {action} ON ai_job_resolutions '
                "BEGIN SELECT RAISE(ABORT, 'AI reconciliation decisions are immutable'); END")
    elif connection.dialect.name == 'postgresql':
        connection.exec_driver_sql("""CREATE FUNCTION uc_ai_resolution_immutable() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN
            RAISE EXCEPTION 'AI reconciliation decisions are immutable'; END $$""")
        connection.exec_driver_sql('CREATE TRIGGER uc_ai_resolution_no_mutation BEFORE UPDATE OR DELETE '
            'ON ai_job_resolutions FOR EACH ROW EXECUTE FUNCTION uc_ai_resolution_immutable()')
