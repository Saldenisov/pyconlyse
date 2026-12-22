from __future__ import annotations
from typing import Any, NamedTuple
from lvkit.positional_cluster import replace_fields

class Var2SupEcartLuEcrVdirecteResult(NamedTuple):
    voie_directe_sortie: tuple

def var_2_sup_ecart_lu_ecr_vdirecte(ecart_lu__écrit_: float=0.5, voie_directe_entrée: tuple=None) -> Var2SupEcartLuEcrVdirecteResult:
    local_2985 = voie_directe_entrée
    difference = voie_directe_entrée[0][5] - voie_directe_entrée[0][6]
    difference_3460 = voie_directe_entrée[1][5] - voie_directe_entrée[1][6]
    difference_3545 = voie_directe_entrée[2][5] - voie_directe_entrée[2][6]
    difference_3571 = voie_directe_entrée[3][5] - voie_directe_entrée[3][6]
    difference_3592 = voie_directe_entrée[4][5] - voie_directe_entrée[4][6]
    difference_3659 = voie_directe_entrée[5][5] - voie_directe_entrée[5][6]
    difference_3678 = voie_directe_entrée[6][5] - voie_directe_entrée[6][6]
    difference_3697 = voie_directe_entrée[7][5] - voie_directe_entrée[7][6]
    difference_3728 = voie_directe_entrée[8][5] - voie_directe_entrée[8][6]
    difference_3823 = voie_directe_entrée[9][5] - voie_directe_entrée[9][6]
    difference_3842 = voie_directe_entrée[10][5] - voie_directe_entrée[10][6]
    abs_x = abs(difference)
    abs_x_3478 = abs(difference_3460)
    abs(difference_3545)
    abs_x_3582 = abs(difference_3571)
    abs_x_3651 = abs(difference_3592)
    abs_x_3670 = abs(difference_3659)
    abs_x_3689 = abs(difference_3678)
    abs_x_3708 = abs(difference_3697)
    abs_x_3815 = abs(difference_3728)
    abs_x_3834 = abs(difference_3823)
    abs_x_3853 = abs(difference_3842)
    cluster = replace_fields(local_2985, (((0, 2), abs_x > ecart_lu__écrit_), ((1, 2), abs_x_3478 > ecart_lu__écrit_), ((2, 2), False), ((3, 2), abs_x_3582 > ecart_lu__écrit_), ((4, 2), abs_x_3651 > ecart_lu__écrit_), ((5, 2), abs_x_3670 > ecart_lu__écrit_), ((6, 2), abs_x_3689 > ecart_lu__écrit_), ((7, 2), abs_x_3708 > ecart_lu__écrit_), ((8, 2), abs_x_3815 > ecart_lu__écrit_), ((9, 2), abs_x_3834 > ecart_lu__écrit_), ((10, 2), abs_x_3853 > ecart_lu__écrit_)))
    local_2985 = cluster
    return Var2SupEcartLuEcrVdirecteResult(voie_directe_sortie=local_2985)
